#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12"
# dependencies = ["pyarrow==26.0.1", "numpy==2.5.5"]
# ///
"""A second opinion on the synthetic suite's references.

tests/synthetic computes its references in Python, following q semantics as
we read them in KX's documentation. A misreading shared by that generator
and the translator would pass unnoticed. This script rebuilds the suite's
export as a q HDB, runs the suite's q queries on PeachQ (an independent
implementation of q) through capture.py reference, and compares the results
with the Python references under the harness's rules. A difference means
our reading of q or PeachQ is wrong: either way it needs a look.

  uv run tests/peachq/crosscheck.py SYNTHETIC_DIR Q [PORT]
SYNTHETIC_DIR is what tests/synthetic/run.sh leaves in the copy root
(export/, reference/, queries.jsonl, params.json). Exit 1 on any difference.
"""
import datetime as dt
import json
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

# partitioned tables: the columns the queries use, with the type q loads them as
SPEC = {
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


def build(syn: Path, w: Path, q: str):
    for t, cols in SPEC.items():
        for f in sorted((syn / "export" / t).glob("date=*/*.parquet")):
            day = f.parent.name.split("=")[1].replace("-", ".")
            tab = pq.read_table(f, columns=[c for c, _ in cols])
            data = {c: (tab.column(c).cast("int64") if ty in ("P", "N") else tab.column(c)).to_pylist() for c, ty in cols}
            out = w / "csv" / t / f"{day}.csv"
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(",".join(data) + "\n" + "".join(
                ",".join(qtext(v, ty) for v, (_, ty) in zip(row, cols)) + "\n" for row in zip(*data.values())))
    inst = pq.read_table(syn / "export" / "instruments.parquet").to_pylist()
    (w / "csv" / "instruments.csv").write_text("sym,name,lot\n" + "".join(
        f"{r['sym']},{r['name']},{r['lot']}\n" for r in inst))
    shutil.copy(syn / "export" / "ticks.csv", w / "csv" / "ticks.csv")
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


def main():
    syn, q = Path(sys.argv[1]).resolve(), sys.argv[2]
    port = sys.argv[3] if len(sys.argv) > 3 else "15050"
    w = syn / "peachq_crosscheck"
    shutil.rmtree(w, ignore_errors=True)
    (w / "csv").mkdir(parents=True)
    build(syn, w, q)
    params = json.loads((syn / "params.json").read_text()) if (syn / "params.json").exists() else {}
    defs = "".join(f"{k}:`$({';'.join(json.dumps(v) for v in vs)});\n" for k, vs in params.items()
                   if isinstance(vs, list) and len(vs) > 1)
    (w / "serve.q").write_text(f'system "l {w}/hdb";\n{defs}')
    p = subprocess.Popen([q, str(w / "serve.q"), "-p", port], stdout=open(w / "serve.log", "w"),
                         stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
    try:
        time.sleep(1.5)
        env = {k: v for k, v in os.environ.items() if k not in ("KDB_USER", "KDB_PASSWORD")}
        subprocess.run(["uv", "run", "-q", str(ROOT / "plugin" / "scripts" / "capture.py"), "reference",
                        "--kdb", f"localhost:{port}", "--queries", str(syn / "queries.jsonl"), "--out",
                        str(w / "reference")], check=True, env=env, cwd=w)
    finally:
        p.terminate()
        p.wait(10)
    bad = []
    for qd in map(json.loads, (syn / "queries.jsonl").read_text().splitlines()):
        got = w / "reference" / f"{qd['id']}.csv"
        res = compare(syn / "reference" / f"{qd['id']}.csv", got, qd.get("ordered", True),
                      float_rel=qd.get("float_rel")) if got.exists() else {"status": "MISSING"}
        print(f"{qd['id']}: {res['status']}" + ("" if res["status"] == "PASS" else f" {json.dumps(res)[:300]}"))
        bad += [] if res["status"] == "PASS" else [qd["id"]]
    print("CROSSCHECK " + ("OK: PeachQ agrees with every reference" if not bad else f"DIFFERENT in {bad}"))
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
