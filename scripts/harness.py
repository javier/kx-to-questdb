#!/usr/bin/env python3
"""Shadow-query validation harness: run QuestDB translations of the NYSE TAQ
benchmark queries and compare each result with the reference output.

Comparison follows KX's src/compareOutput.q: same row count, same column
names (any order), then cell by cell in row order; floats within 5e-5.
Differences of representation between engines are normalised first:
  - temporals: q timespans (0D08:30:00.000000001), times (08:30:00) and ISO
    timestamps (2026-07-01T08:30:00.000000001Z) all become ns since midnight
    (the data is a single day)
  - booleans: true/false -> 1/0
  - nulls: '', nan, -nan, null -> ''
  - surrounding whitespace is ignored
Queries whose `sortby` in querymeta.psv is empty have no defined order and are
compared as multisets. For ordered queries that mismatch, the harness also
checks (for files up to --unordered-limit MB) whether the rows match ignoring
order, and reports "ORDER" instead of "FAIL" when they do.

Translation file: PSV with header idx|query. Placeholders in the query:
  {freqInstr} {infreqInstr}          -> 'SYM'
  {fiftyInstrs} {thousandInfreqInstrs} -> ('A', 'B', ...)
  {date}                              -> 2026-07-01 (bare, usable in TICK)
A query cell starting with "--skip" is recorded as SKIP with its reason.

Usage: python3 harness.py --translations FILE --reference DIR --querymeta FILE
          --paramdir DIR --date 20260701 --out DIR [--idx 1-10] [--host ...]
"""
import argparse
import csv
import datetime as dt
import json
import math
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

csv.field_size_limit(1 << 30)
FLOAT_ABS = 5e-5
FLOAT_REL = 1e-6

RE_SPAN = re.compile(r"^(?:0D)?(\d\d):(\d\d)(?::(\d\d)(?:\.(\d{1,9}))?)?$")
RE_ISO = re.compile(r"^\d{4}-\d\d-\d\dT(\d\d):(\d\d):(\d\d)(?:\.(\d{1,9}))?Z?$")
NULLS = {"", "nan", "-nan", "null", "none"}


def parse_idx(s: str) -> set:
    out = set()
    for part in s.split(","):
        if "-" in part:
            a, b = part.split("-", 1)
            out.update(range(int(a), int(b) + 1))
        else:
            out.add(int(part))
    return out


def norm(v: str):
    """Return a normalised value: '' for null, ('t', ns) for temporals,
    float for numbers, str otherwise."""
    v = v.strip()
    lv = v.lower()
    if lv in NULLS:
        return ""
    if lv == "true":
        return 1.0
    if lv == "false":
        return 0.0
    m = RE_SPAN.match(v) or RE_ISO.match(v)
    if m:
        h, mi, s, frac = m.groups()
        ns = ((int(h) * 60 + int(mi)) * 60 + int(s or 0)) * 1_000_000_000
        if frac:
            ns += int(frac.ljust(9, "0"))
        return ("t", ns)
    try:
        f = float(v)
        if math.isnan(f):
            return ""
        return f
    except ValueError:
        return v


def eq(a, b) -> bool:
    if isinstance(a, float) and isinstance(b, float):
        if math.isinf(a) or math.isinf(b):
            return a == b
        d = abs(a - b)
        return d < FLOAT_ABS or d <= FLOAT_REL * max(abs(a), abs(b))
    return a == b


def sort_key(row):
    out = []
    for v in row:
        if isinstance(v, float):
            out.append((1, round(v, 4), ""))
        elif isinstance(v, tuple):
            out.append((2, v[1], ""))
        elif v == "":
            out.append((0, 0, ""))
        else:
            out.append((3, 0, v))
    return out


class Mismatch(Exception):
    pass


def compare(ref_path: Path, got_path: Path, ordered: bool, unordered_limit_mb: int) -> dict:
    with open(ref_path, newline="") as fr, open(got_path, newline="") as fg:
        rr, rg = csv.reader(fr), csv.reader(fg)
        ref_cols = next(rr, [])
        got_cols = next(rg, [])
        if sorted(ref_cols) != sorted(got_cols):
            return {"status": "FAIL", "reason": "columns",
                    "missing": [c for c in ref_cols if c not in got_cols],
                    "extra": [c for c in got_cols if c not in ref_cols]}
        pos = [got_cols.index(c) for c in ref_cols]
        if ordered:
            n = 0
            for rrow, grow in zip(rr, rg):
                n += 1
                for i, c in enumerate(ref_cols):
                    a, b = norm(rrow[i]), norm(grow[pos[i]])
                    if not eq(a, b):
                        res = {"status": "FAIL", "reason": "value", "row": n, "column": c,
                               "ref": rrow[i], "got": grow[pos[i]]}
                        return maybe_order_only(ref_path, got_path, pos, res, unordered_limit_mb)
            rest_r = sum(1 for _ in rr)
            rest_g = sum(1 for _ in rg)
            if rest_r or rest_g:
                return {"status": "FAIL", "reason": "rowcount",
                        "ref_rows": n + rest_r, "got_rows": n + rest_g}
            return {"status": "PASS", "rows": n}
    return unordered(ref_path, got_path, pos)


def load_rows(path: Path, pos=None):
    with open(path, newline="") as f:
        r = csv.reader(f)
        next(r, None)
        if pos is None:
            return [[norm(v) for v in row] for row in r]
        return [[norm(row[p]) for p in pos] for row in r]


def unordered(ref_path: Path, got_path: Path, pos) -> dict:
    a = sorted(load_rows(ref_path), key=sort_key)
    b = sorted(load_rows(got_path, pos), key=sort_key)
    if len(a) != len(b):
        return {"status": "FAIL", "reason": "rowcount", "ref_rows": len(a), "got_rows": len(b)}
    for n, (x, y) in enumerate(zip(a, b), 1):
        for i, (u, v) in enumerate(zip(x, y)):
            if not eq(u, v):
                return {"status": "FAIL", "reason": "value(unordered)", "sorted_row": n,
                        "col_index": i, "ref": str(u), "got": str(v)}
    return {"status": "PASS", "rows": len(a), "unordered": True}


def maybe_order_only(ref_path, got_path, pos, res, limit_mb):
    size = max(ref_path.stat().st_size, got_path.stat().st_size) / 1e6
    if size > limit_mb:
        res["order_check"] = f"skipped ({size:.0f} MB)"
        return res
    u = unordered(ref_path, got_path, pos)
    if u["status"] == "PASS":
        res["status"] = "ORDER"
        res["reason"] = "same rows, different order"
    return res


def load_params(param_dir: Path, date: dt.date) -> dict:
    def q(s):
        return "'" + s.replace("'", "''") + "'"

    def single(n):
        return q((param_dir / f"{n}.txt").read_text().strip())

    def lst(n):
        vals = [l.strip() for l in (param_dir / f"{n}.txt").read_text().splitlines() if l.strip()]
        return "(" + ", ".join(q(v) for v in vals) + ")"

    return {
        "freqInstr": single("freqInstr"),
        "infreqInstr": single("infreqInstr"),
        "fiftyInstrs": lst("fiftyInstrs"),
        "thousandInfreqInstrs": lst("thousandInfreqInstrs"),
        "date": date.isoformat(),
    }


def substitute(query: str, params: dict) -> str:
    def rep(m):
        k = m.group(1)
        if k not in params:
            raise KeyError(f"unknown placeholder {{{k}}}")
        return params[k]
    return re.sub(r"\{([A-Za-z]+)\}", rep, query)


def export(host: str, query: str, out: Path) -> float:
    url = f"http://{host}/exp?" + urllib.parse.urlencode({"query": query})
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(url, timeout=3600) as r, open(out, "wb") as f:
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                f.write(chunk)
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")
        try:
            body = json.loads(body).get("error", body)
        except ValueError:
            pass
        raise RuntimeError(body.strip()[:500])
    return time.perf_counter() - t0


def read_psv(path: Path) -> dict:
    rows = {}
    lines = path.read_text().splitlines()
    header = lines[0].split("|")
    for line in lines[1:]:
        if not line.strip():
            continue
        cols = line.split("|")
        d = dict(zip(header, cols))
        if len(cols) > len(header):  # a '|' inside the query
            d[header[-1]] = "|".join(cols[len(header) - 1:])
        rows[int(d["idx"])] = d
    return rows


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--translations", type=Path, required=True)
    p.add_argument("--reference", type=Path, required=True)
    p.add_argument("--querymeta", type=Path, required=True)
    p.add_argument("--paramdir", type=Path, required=True)
    p.add_argument("--date", required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--idx", type=parse_idx)
    p.add_argument("--host", default="localhost:9000")
    p.add_argument("--unordered-limit", type=int, default=200, help="MB")
    p.add_argument("--keep", action="store_true", help="keep QuestDB CSV outputs")
    p.add_argument("--hint", help="hint to inject after every SELECT, e.g. no_index or no_covering")
    a = p.parse_args()

    date = dt.datetime.strptime(a.date, "%Y%m%d").date()
    params = load_params(a.paramdir, date)
    meta = read_psv(a.querymeta)
    trans = read_psv(a.translations)
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "output").mkdir(exist_ok=True)
    results = []
    for idx in sorted(meta):
        if a.idx and idx not in a.idx:
            continue
        ordered = bool(meta[idx].get("sortby", "").strip())
        rec = {"idx": idx, "description": meta[idx].get("description", "")}
        t = trans.get(idx)
        if t is None or not t["query"].strip():
            rec.update(status="MISSING")
        elif t["query"].lstrip().startswith("--skip"):
            rec.update(status="SKIP", reason=t["query"].strip()[6:].strip())
        else:
            got = a.out / "output" / f"queryoutput_{idx}.csv"
            try:
                sql = substitute(t["query"], params)
                if a.hint:
                    sql = re.sub(r"(?i)\bSELECT\b", f"SELECT /*+ {a.hint} */", sql)
                rec["seconds"] = round(export(a.host, sql, got), 3)
                rec.update(compare(a.reference / f"queryoutput_{idx}.csv", got, ordered,
                                   a.unordered_limit))
            except Exception as e:  # noqa: BLE001 - report every failure
                rec.update(status="ERROR", reason=str(e)[:500])
            if not a.keep and got.exists() and rec.get("status") == "PASS":
                got.unlink()
        results.append(rec)
        print(json.dumps(rec), flush=True)

    counts = {}
    for r in results:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    summary = {"total": len(results), **counts}
    (a.out / "results.jsonl").write_text("".join(json.dumps(r) + "\n" for r in results))
    (a.out / "summary.json").write_text(json.dumps(summary, indent=1) + "\n")
    print("SUMMARY " + json.dumps(summary), flush=True)


if __name__ == "__main__":
    main()
