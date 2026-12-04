#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12"
# dependencies = ["pyarrow==26.0.1", "numpy==2.5.5"]
# ///
"""A second opinion on the generated suites' references.

tests/synthetic and tests/schema2 compute their references in Python,
following q semantics as we read them in KX's documentation. A misreading
shared by a generator and the translator would pass unnoticed. This script
rebuilds a suite's data in q, runs the suite's q queries on PeachQ (an
implementation of q written independently of this project) through
capture.py reference, and compares the results with the Python references
under the harness's rules. A difference means our reading of q or PeachQ is
wrong: either way it needs a look.

  uv run tests/peachq/crosscheck.py synthetic|schema2 SUITE_DIR Q [PORT]
SUITE_DIR is what the suite's run.sh leaves in the copy root (export/,
reference/, queries.jsonl, params.json). Exit 1 on any difference.

synthetic: all nine queries, on a date-partitioned HDB built from the export.
schema2: eleven of its twelve queries, on tables built from q source
literals so that strings with commas, quotes and newlines survive. The
month-partitioned book becomes one flat table with a real month column, rows
in partition then file order (PeachQ 0.92 does not take month partition
values). The two functions ported to Python run from the q source the
fixture provides. Not covered: the function whose source is withheld, which
has no reference by design.
"""
import csv
import datetime as dt
import io
import json
import math
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pyarrow.parquet as pq

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "plugin" / "scripts"))
from kdbmig.compare import compare  # noqa: E402

Q2000 = dt.date(2000, 1, 1)

# ---------------------------------------------------------------- synthetic: CSV into an HDB

SPEC = {  # partitioned tables: columns the queries use, with the type q loads them as
    "orders": [("ts", "P"), ("order", "J"), ("offset", "H"), ("sample", "E"), ("qty", "J"), ("side", "C"),
               ("venue", "S"), ("settle", "D")],
    "fx": [("time", "N"), ("sym", "S"), ("bid", "F"), ("ask", "F"), ("bsize", "J"), ("asize", "J"), ("src", "C"),
           ("latency", "N"), ("active", "B")],
}


def qtext(v, t):
    """A value as q's CSV loader reads it for type t; nulls empty (a space for char)."""
    if v is None:
        return " " if t == "C" else ""
    if t in ("P", "N"):  # int64 nanoseconds: since the Unix epoch, or a duration
        d, r = divmod(v, 86400 * 10**9)
        hms = f"{r // 3600 // 10**9:02d}:{r // 60 // 10**9 % 60:02d}:{r // 10**9 % 60:02d}.{r % 10**9:09d}"
        if t == "N":
            return f"{d}D{hms}"
        return (dt.date(1970, 1, 1) + dt.timedelta(days=d)).strftime("%Y.%m.%d") + "D" + hms
    if t == "D":
        return v.strftime("%Y.%m.%d")
    if t == "B":
        return "1" if v else "0"
    if t in ("E", "F"):
        return repr(float(v))
    return str(v)


def build_synthetic(suite: Path, w: Path, q: str) -> str:
    for t, cols in SPEC.items():
        for f in sorted((suite / "export" / t).glob("date=*/*.parquet")):
            day = f.parent.name.split("=")[1].replace("-", ".")
            tab = pq.read_table(f, columns=[c for c, _ in cols])
            data = {c: (tab.column(c).cast("int64") if ty in ("P", "N") else tab.column(c)).to_pylist() for c, ty in cols}
            out = w / "csv" / t / f"{day}.csv"
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(",".join(data) + "\n" + "".join(
                ",".join(qtext(v, ty) for v, (_, ty) in zip(row, cols)) + "\n" for row in zip(*data.values())))
    inst = pq.read_table(suite / "export" / "instruments.parquet").to_pylist()
    (w / "csv" / "instruments.csv").write_text("sym,name,lot\n" + "".join(
        f"{r['sym']},{r['name']},{r['lot']}\n" for r in inst))
    shutil.copy(suite / "export" / "ticks.csv", w / "csv" / "ticks.csv")
    types = {t: "".join(ty for _, ty in cols) for t, cols in SPEC.items()}
    # partitions are written as they are (no re-sort), so q's table order is the export's
    (w / "build.q").write_text(f"""
db:hsym `$"{w}/hdb";
src:"{w}/csv/";
ld:{{[ty;f] (ty;enlist ",") 0: hsym `$f}};
part:{{[t;ty;f] (` sv db,(`$-4_f),t,`) set .Q.en[db] ld[ty;src,string[t],"/",f]}};
{{[t;ty] part[t;ty] each {{x where x like "*.csv"}} string key hsym `$src,string t}}'[`orders`fx;("{types['orders']}";"{types['fx']}")];
(` sv db,`instruments) set `sym xkey ("S*I";enlist ",") 0: hsym `$src,"instruments.csv";
(` sv db,`ticks,`) set .Q.en[db] ("TSFJB";enlist ",") 0: hsym `$src,"ticks.csv";
.Q.chk db;
exit 0
""")
    subprocess.run([q, str(w / "build.q")], check=True, stdin=subprocess.DEVNULL)
    params = json.loads((suite / "params.json").read_text()) if (suite / "params.json").exists() else {}
    defs = "".join(f"{k}:`$({';'.join(json.dumps(v) for v in vs)});\n" for k, vs in params.items()
                   if isinstance(vs, list) and len(vs) > 1)
    return f'system "l {w}/hdb";\n{defs}'


# ---------------------------------------------------------------- schema2: q source literals

def qstr(s):
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "\\r") + '"'


def qfloat(v):
    if v is None or math.isnan(v):
        return "0n"
    if math.isinf(v):
        return "0w" if v > 0 else "-0w"
    return repr(float(v))


def vec(vals, t):
    """A q expression for a column of q type t (p and n from raw ns, d from raw days since 2000)."""
    if not vals:
        raise ValueError("empty column")
    one = "enlist " if len(vals) == 1 else ""
    if t == "s":
        return "`$" + one + "(" + ";".join(qstr(v or "") for v in vals) + ")"
    if t == "C":
        return one + "(" + ";".join(qstr(v or "") for v in vals) + ")"
    if t == "c":
        return one + qstr("".join(v or " " for v in vals))
    if t in ("f", "e"):
        return f'"{t}"$' + one + " ".join(qfloat(v) for v in vals)
    if t in ("p", "n"):
        return f'"{t}"$' + one + " ".join("0N" if v is None else str(int(v)) for v in vals) + "j"
    if t == "d":
        return '"d"$' + one + " ".join("0N" if v is None else str(int(v)) for v in vals) + "i"
    if t == "m":  # month literals, "2026.07"
        return one + " ".join(vals) + "m"
    if t == "j":
        return one + " ".join("0N" if v is None else str(int(v)) for v in vals) + "j"
    if t == "F":  # a float vector per row; empty and one-item rows need their own forms
        cell = lambda xs: ('"f"$()' if not xs else "enlist " + qfloat(xs[0]) + "f" if len(xs) == 1  # noqa: E731
                           else " ".join(qfloat(x) for x in xs) + "f")
        return one + "(" + ";".join(cell(v) for v in vals) + ")"
    raise ValueError(t)


def table(name, cols):
    return f"{name}:flip `" + "`".join(c for c, _, _ in cols) + "!(" + ";".join(vec(v, t) for _, t, v in cols) + ");\n"


SCHEMA2_IDS = ["book_last_by_instrument", "book_best_eth", "fills_vwap_by_user_day", "fills_like",
               "fills_qty_15m", "fills_aj_book", "fills_per_account_lj", "sensors_avg_window", "empty_select",
               "risk_breaches", "risk_eod"]
EPOCH2000 = 946_684_800 * 10**9


def build_schema2(suite: Path, w: Path, q: str) -> str:
    ex = pq.read_table(suite / "export" / "executions.parquet")
    col = lambda t, c: t.column(c).to_pylist()  # noqa: E731
    src = table("executions", [
        ("ts", "p", col(ex, "ts")), ("orderId", "s", col(ex, "orderId")), ("user", "s", col(ex, "user")),
        ("instrument", "s", col(ex, "instrument")), ("qty", "e", col(ex, "qty")), ("price", "f", col(ex, "price")),
        ("fee", "f", col(ex, "fee")), ("liquidity", "c", col(ex, "liquidity")), ("tradeDate", "d", col(ex, "tradeDate"))])
    se = pq.read_table(suite / "export" / "sensors.parquet")
    src += table("sensors", [("t", "n", se.column("t").cast("int64").to_pylist()), ("unit", "s", col(se, "unit")),
                             ("reading", "f", col(se, "reading"))])
    src += "empty:([] ts:`timestamp$(); sym:`symbol$(); x:`float$());\n"
    rows = list(csv.DictReader(io.StringIO((suite / "export" / "accounts.csv").read_text(), newline="")))
    day = lambda s: (dt.date(*map(int, s.split("."))) - Q2000).days if s else None  # noqa: E731
    src += table("accounts", [
        ("user", "s", [r["user"] for r in rows]), ("name", "C", [r["name"] for r in rows]),
        ("country", "s", [r["country"] for r in rows]),
        ("limit", "f", [float("inf") if r["limit"] == "0w" else float(r["limit"]) if r["limit"] else None for r in rows]),
        ("date", "d", [day(r["date"]) for r in rows])])
    src += "accounts:`user xkey accounts;\n"
    # book: month partitions on disk in the fixture. PeachQ 0.92 does not take
    # month partition values, so it gets one flat table with the virtual month
    # column made real, rows in the order a partitioned HDB returns them
    # (partition order, then file order).
    parts = sorted((suite / "export" / "book").glob("*/book.parquet"))
    bk = {c: [] for c in ("month", "index", "exchTime", "recvTime", "instrument", "bidPx", "bidSz", "askPx",
                          "askSz", "venue")}
    for f in parts:
        t = pq.read_table(f)
        bk["month"] += [f.parent.name] * t.num_rows
        for c in ("exchTime", "recvTime"):
            bk[c] += [v - EPOCH2000 for v in t.column(c).cast("int64").to_pylist()]
        for c in ("index", "instrument", "bidPx", "bidSz", "askPx", "askSz", "venue"):
            bk[c] += [str(v) if c in ("instrument", "venue") else v for v in t.column(c).to_pylist()]
    types = {"month": "m", "index": "j", "exchTime": "p", "recvTime": "p", "instrument": "s", "bidPx": "F",
             "bidSz": "F", "askPx": "F", "askSz": "F", "venue": "s"}
    src += table("book", [(c, types[c], v) for c, v in bk.items()])
    # the q functions the risk queries call, as the fixture provides them
    funcs = {x["functions"] for x in map(json.loads, (suite / "queries.jsonl").read_text().splitlines())
             if x.get("functions")}
    return src + "".join(funcs)


# ---------------------------------------------------------------- run and compare

def main():
    kind, suite, q = sys.argv[1], Path(sys.argv[2]).resolve(), sys.argv[3]
    port = sys.argv[4] if len(sys.argv) > 4 else "15050"
    w = suite / "peachq_crosscheck"
    shutil.rmtree(w, ignore_errors=True)
    (w / "csv").mkdir(parents=True)
    queries = [x for x in map(json.loads, (suite / "queries.jsonl").read_text().splitlines())]
    if kind == "synthetic":
        serve = build_synthetic(suite, w, q)
    elif kind == "schema2":
        serve = build_schema2(suite, w, q)
        queries = [x for x in queries if x["id"] in SCHEMA2_IDS]
    else:
        sys.exit(__doc__)
    (w / "queries.jsonl").write_text("".join(json.dumps(x) + "\n" for x in queries))
    (w / "serve.q").write_text(serve)
    p = subprocess.Popen([q, str(w / "serve.q"), "-p", port], stdout=open(w / "serve.log", "w"),
                         stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
    try:
        time.sleep(2)
        env = {k: v for k, v in os.environ.items() if k not in ("KDB_USER", "KDB_PASSWORD")}
        subprocess.run(["uv", "run", "-q", str(ROOT / "plugin" / "scripts" / "capture.py"), "reference",
                        "--kdb", f"localhost:{port}", "--queries", str(w / "queries.jsonl"), "--out",
                        str(w / "reference")], check=True, env=env, cwd=w)
    finally:
        p.terminate()
        p.wait(10)
    bad = []
    for qd in queries:
        got = w / "reference" / f"{qd['id']}.csv"
        res = compare(suite / "reference" / f"{qd['id']}.csv", got, qd.get("ordered", True),
                      float_rel=qd.get("float_rel")) if got.exists() else {"status": "MISSING"}
        print(f"{qd['id']}: {res['status']}" + ("" if res["status"] == "PASS" else f" {json.dumps(res)[:300]}"))
        bad += [] if res["status"] == "PASS" else [qd["id"]]
    print(f"CROSSCHECK {kind} " + (f"OK: PeachQ agrees with all {len(queries)} references" if not bad
                                   else f"DIFFERENT in {bad}"))
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
