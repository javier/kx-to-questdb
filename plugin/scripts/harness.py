#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12"
# dependencies = ["questdb==6.1.0", "pyarrow==26.0.1", "numpy==2.5.5", "pandas==3.1.1"]
# ///
"""Shadow-query validation harness: run QuestDB translations of q queries and
compare each result with the reference output (kdb+ output saved as CSV, or
another engine's output checked against q semantics).

Results are read over QWP, not REST, so an infinite double reaches the
comparison as Infinity (REST prints it as null). --host is host:port or a
connect string (wss, tls_roots, tls_verify=unsafe_off for self-signed demo
boxes); credentials come from QDB_TOKEN or QDB_USERNAME/QDB_PASSWORD. See
kdbmig/qdb.py.

Inputs
  --queries     query inventory: JSONL lines {"id", "q", "ordered", "description",
                "float_rel"}; float_rel (optional) widens the relative float
                tolerance for that query, e.g. 1e-4 where q's result is a real:
                q's sum over reals returns a real accumulated in single
                precision, and summation order changes its last digits
                or KX-style querymeta PSV (idx|sortby|description...; an empty
                sortby means the result has no defined order)
  --translations  directory of <id>.sql files (full-line -- comments are
                notes and are stripped), PSV id|query, or JSONL {"id", "sql"}.
                A translation starting with "--skip" is recorded as SKIP with
                the rest of the line as the reason.
  --reference   directory of reference CSVs, named by --ref-pattern
                (default "{id}.csv"; KX benchmark: "queryoutput_{id}.csv")
  --params      JSON {name: value}: strings become 'quoted', lists become
                ('a', 'b'), numbers stay bare, {"raw": "..."} is inserted as is.
                Placeholders in translations are {name}.

Output (--out DIR): results.jsonl (one record per query, with the first
differing row on failure), summary.json, output/<id>.csv for non-passing
queries (all with --keep).

Statuses: PASS, ORDER (same rows, different order), FAIL, ERROR (QuestDB
rejected the SQL), MISSING (no translation), SKIP, NOREF (no reference file).

Usage: uv run harness.py --queries Q --translations T --reference DIR
          --out DIR [--params P] [--ids 1,3,5-9] [--host localhost:9000]
          [--ref-pattern "{id}.csv"] [--hint no_index] [--keep]
"""
import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from kdbmig.compare import compare  # noqa: E402
# kdbmig.qwp (questdb, pyarrow) is imported in main(): qsql.py imports this
# module for load_params/substitute and runs without those packages


def read_psv(path: Path) -> list:
    lines = path.read_text().splitlines()
    header = [h.strip() for h in lines[0].split("|")]
    out = []
    for line in lines[1:]:
        if not line.strip():
            continue
        cols = line.split("|")
        d = dict(zip(header, cols))
        if len(cols) > len(header):  # '|' inside the last column
            d[header[-1]] = "|".join(cols[len(header) - 1:])
        out.append(d)
    return out


def read_jsonl(path: Path) -> list:
    return [json.loads(l) for l in path.read_text().splitlines() if l.strip()]


def load_queries(path: Path) -> dict:
    out = {}
    if path.suffix == ".jsonl":
        for r in read_jsonl(path):
            out[str(r["id"])] = {"ordered": r.get("ordered", True),
                                 "description": r.get("description", ""),
                                 "float_rel": r.get("float_rel"), "q": r.get("q")}
    else:
        for r in read_psv(path):
            qid = (r.get("id") or r.get("idx")).strip()
            ordered = (bool(r.get("sortby", "").strip()) if "sortby" in r
                       else r.get("ordered", "1").strip().lower() not in ("0", "false", "no"))
            out[qid] = {"ordered": ordered, "description": r.get("description", "")}
    return out


def strip_comments(sql: str) -> str:
    """Drop full-line -- comments (translator notes); keep a leading --skip."""
    lines = sql.strip().splitlines()
    if lines and lines[0].lstrip().startswith("--skip"):
        return sql.strip()
    return "\n".join(l for l in lines if not l.lstrip().startswith("--")).strip().rstrip(";")


PORT = "--port "
SLOW_PORT_S = 2.0  # a port's loop over 100k rows takes tens of ms on arrays; seconds mean DataFrame rows


def load_translations(path: Path) -> dict:
    if path.is_dir():
        out = {f.stem: strip_comments(f.read_text()) for f in sorted(path.glob("*.sql"))}
        for f in sorted(path.glob("*.py")):  # Python ports, see kdbmig/port.py
            if f.stem in out:
                raise SystemExit(f"{f.stem}: both {f.stem}.sql and {f.stem}.py; keep one")
            out[f.stem] = PORT + str(f.resolve())
        return out
    if path.suffix == ".jsonl":
        return {str(r["id"]): r["sql"] for r in read_jsonl(path)}
    out = {}
    for r in read_psv(path):
        qid = (r.get("id") or r.get("idx")).strip()
        out[qid] = r.get("query") or r.get("sql") or ""
    return out


def load_params(path) -> dict:
    if not path:
        return {}
    out = {}

    def lit(v):
        if isinstance(v, bool):
            return "true" if v else "false"
        if isinstance(v, (int, float)):
            return repr(v)
        return "'" + str(v).replace("'", "''") + "'"

    for k, v in json.loads(Path(path).read_text()).items():
        if isinstance(v, dict) and "raw" in v:
            out[k] = str(v["raw"])
        elif isinstance(v, list):
            out[k] = "(" + ", ".join(lit(x) for x in v) + ")"
        else:
            out[k] = lit(v)
    return out


def substitute(query: str, params: dict) -> str:
    def rep(m):
        k = m.group(1)
        if k not in params:
            raise KeyError(f"unknown placeholder {{{k}}}")
        return params[k]
    return re.sub(r"\{([A-Za-z_][A-Za-z0-9_]*)\}", rep, query)


def parse_ids(s: str) -> set:
    out = set()
    for part in s.split(","):
        if re.fullmatch(r"\d+-\d+", part):
            a, b = part.split("-")
            out.update(str(i) for i in range(int(a), int(b) + 1))
        else:
            out.add(part)
    return out


def id_order(k: str):
    return (0, int(k), "") if k.isdigit() else (1, 0, k)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--queries", type=Path, required=True)
    p.add_argument("--translations", type=Path, required=True)
    p.add_argument("--reference", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--params", type=Path)
    p.add_argument("--ids", type=parse_ids)
    p.add_argument("--host", help="host:port or connect string (default $QDB_CLIENT_CONF, else localhost:9000)")
    p.add_argument("--ref-pattern", default="{id}.csv")
    p.add_argument("--unordered-limit", type=int, default=200, help="MB")
    p.add_argument("--keep", action="store_true", help="keep QuestDB outputs that pass")
    p.add_argument("--hint", help="optimizer hint to inject after every SELECT, e.g. no_index")
    p.add_argument("--float-rel", action="append", default=[], metavar="ID=REL",
                   help="relative float tolerance for one query (default 1e-6), e.g. 62=1e-4")
    a = p.parse_args()
    a.float_rel = {k: float(v) for k, v in (x.split("=", 1) for x in a.float_rel)}
    from kdbmig.qwp import connect, fetch_csv

    params = load_params(a.params)
    a.raw_params = json.loads(a.params.read_text()) if a.params else {}
    queries = load_queries(a.queries)
    trans = load_translations(a.translations)
    (a.out / "output").mkdir(parents=True, exist_ok=True)
    results = []
    with connect(a.host) as db:
        for qid in sorted(queries, key=id_order):
            if a.ids and qid not in a.ids:
                continue
            rec = run_one(db, fetch_csv, a, qid, queries[qid], trans.get(qid, ""), params)
            results.append(rec)
            print(json.dumps(rec), flush=True)
            log_result(a, qid, queries[qid], trans.get(qid, ""), rec)

    counts = {}
    for r in results:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    summary = {"total": len(results), **counts}
    (a.out / "results.jsonl").write_text("".join(json.dumps(r) + "\n" for r in results))
    (a.out / "summary.json").write_text(json.dumps(summary, indent=1) + "\n")
    print("SUMMARY " + json.dumps(summary), flush=True)


def log_result(a, qid, meta, sql, rec):
    """Journal: the q, the translation (or the port file), the outcome."""
    from kdbmig import journal
    if sql.startswith(PORT):
        path = Path(sql[len(PORT):])
        out, note = journal.file_ref(path), "Python port: SQL cannot express this q (see the port's docstring)"
    else:
        f = a.translations / f"{qid}.sql"
        out = sql if sql.strip() else None
        note = f"no SQL translation: {rec.get('reason')}" if rec["status"] == "SKIP" else None
        if f.is_file():  # the whole file: the translator's -- notes are its reasoning
            out = {"file": journal.file_ref(f), "sql": f.read_text(encoding="utf-8").strip()}
    evidence = {k: v for k, v in rec.items() if k not in ("id", "description", "seconds", "status")}
    journal.record("validate", "run translation against the kdb+ reference", subject=f"query:{qid}",
                   input=meta.get("q") or meta.get("description") or None, output=out, note=note,
                   status=rec["status"], evidence=evidence or None)


def run_one(db, fetch_csv, a, qid, meta, sql, params) -> dict:
    rec = {"id": qid, "description": meta["description"]}
    ref = a.reference / a.ref_pattern.format(id=qid)
    if not sql.strip():
        rec["status"] = "MISSING"
    elif sql.lstrip().startswith("--skip"):
        rec.update(status="SKIP", reason=sql.strip()[6:].strip())
    elif not ref.exists():
        rec.update(status="NOREF", reason=f"no reference file {ref.name}")
    else:
        got = a.out / "output" / f"{qid}.csv"
        try:
            if sql.startswith(PORT):
                from kdbmig.port import run_to_csv
                rec["port"] = Path(sql[len(PORT):]).name
                rec["seconds"] = round(run_to_csv(db, Path(sql[len(PORT):]), a.raw_params, got), 3)
            else:
                text = substitute(sql, params)
                if a.hint:
                    text = re.sub(r"(?i)\bSELECT\b", f"SELECT /*+ {a.hint} */", text)
                rec["seconds"] = round(fetch_csv(db, text, got), 3)
            rel = a.float_rel.get(qid, meta.get("float_rel"))
            if rel is not None:
                rec["float_rel"] = rel
            rec.update(compare(ref, got, meta["ordered"], a.unordered_limit, rel))
            if sql.startswith(PORT) and rec["seconds"] > SLOW_PORT_S:
                rec["warning"] = (f"slow port ({rec['seconds']} s): the loop should run over plain lists or numpy "
                                  f"arrays, never DataFrame rows; SQL should do all the reading and grouping")
        except Exception as e:  # noqa: BLE001 - every failure is a result
            reason = str(e)[:800]
            if sql.startswith(PORT):  # a port's own bug: keep where it happened
                import traceback
                tb = traceback.extract_tb(e.__traceback__)
                here = [f for f in tb if f.filename == sql[len(PORT):]]
                if here:
                    reason += f" (at line {here[-1].lineno}: {here[-1].line})"
                reason = f"{type(e).__name__}: {reason}"
            rec.update(status="ERROR", reason=reason)
        if not a.keep and got.exists() and rec.get("status") == "PASS":
            got.unlink()
    return rec


if __name__ == "__main__":
    main()
