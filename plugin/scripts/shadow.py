#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12"
# dependencies = ["questdb==6.1.0", "pyarrow==26.0.1", "numpy==2.5.5"]
# ///
"""Shadow comparison for the parallel run: on a schedule, run the validated
queries on kdb+ and on QuestDB over the same settled time window and record
any difference.

Each run fixes a window that ends --lag before now (ticks still in flight
are left out of both sides) and starts --window before its end, or at the
start of that day. Queries refer to it with placeholders, written as q
literals in the q and as SQL literals in the translation:

  {shadow_date}       2026.07.02                      '2026-07-02'
  {shadow_from}       2026.07.02D09:00:00.000000000   '2026-07-02T09:00:00.000000Z'
  {shadow_to}         2026.07.02D12:00:00.000000000   '2026-07-02T12:00:00.000000Z'
  {shadow_from_time}  0D09:00:00.000000000            '2026-07-02T09:00:00.000000Z'
  {shadow_to_time}    0D12:00:00.000000000            '2026-07-02T12:00:00.000000Z'
The _time forms are for q tables that keep the time of day in `time`
(tickerplant, RDB and HDB tables); in QuestDB the designated timestamp
holds date and time, so they are the full timestamp.

The q runs on kdb+ (usually the gateway, which sees the RDB and the HDB),
the SQL on QuestDB; results are compared with the harness's rules. Each run
writes <out>/<run>/{kdb,qdb}/<id>.csv and results.jsonl, adds a line to
<out>/history.jsonl, and journals the run and every query that drifted.
Times are UTC; kdb+ times are the tickerplant's (local time unless it runs
with UTC): --kdb-utc-offset shifts the q literals.

With --bridge-state, a window QuestDB does not fully hold (before the
bridge's coverage starts that day, or overlapping a gap it recorded) is not
compared: the run is logged as NOT COVERED with the reason, not as drift.
A `day` window then starts where QuestDB is complete for the day.

Usage:
  uv run shadow.py --kdb gw:5010 --queries queries.jsonl --translations translations --out shadow
       [--ids a,b] [--params params.json] [--lag 2m] [--window 15m|day] [--every 15m] [--runs N]
       [--to 2026-07-02T12:00] [--kdb-utc-offset 0] [--bridge-state bridge_state.json] [--host H]
Exit code: 1 if the last run found a difference.
"""
import argparse
import datetime as dt
import json
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from capture import FN_RESULT, kdb_address, write_q_csv  # noqa: E402
from harness import load_params, load_queries, load_translations, parse_ids, substitute  # noqa: E402
from kdbmig import journal  # noqa: E402
from kdbmig.compare import compare  # noqa: E402
from kdbmig.qipc import QError, connect  # noqa: E402

SPAN = {"s": 1, "m": 60, "h": 3600, "d": 86400}


def seconds(s: str) -> int:
    m = re.fullmatch(r"(\d+)([smhd])", s)
    if not m:
        raise argparse.ArgumentTypeError(f"{s!r}: use e.g. 30s, 2m, 1h")
    return int(m.group(1)) * SPAN[m.group(2)]


def window(a, now: dt.datetime):
    to = (dt.datetime.fromisoformat(a.to).replace(tzinfo=dt.timezone.utc) if a.to
          else (now - dt.timedelta(seconds=a.lag)).replace(second=0, microsecond=0))
    frm = (to.replace(hour=0, minute=0, second=0, microsecond=0) if a.window == "day"
           else to - dt.timedelta(seconds=seconds(a.window)))
    return frm, to


def q_literals(frm, to, offset_h):
    """The window as q literals, in the kdb+ process's time (UTC + offset):
    timestamps, and timespans for time-of-day columns (tickerplant tables
    keep the time of day in `time`, q/architecture/tickq)."""
    def ts(x):
        x = x + dt.timedelta(hours=offset_h)
        return f"{x:%Y.%m.%dD%H:%M:%S}.{x.microsecond * 1000:09d}"

    def tod(x):
        x = x + dt.timedelta(hours=offset_h)
        return f"0D{x:%H:%M:%S}.{x.microsecond * 1000:09d}"
    return {"shadow_date": f"{(to + dt.timedelta(hours=offset_h)):%Y.%m.%d}",
            "shadow_from": ts(frm), "shadow_to": ts(to),
            "shadow_from_time": tod(frm), "shadow_to_time": tod(to)}


def sql_literals(frm, to):
    """In QuestDB the designated timestamp holds date and time: the time-of-day
    placeholders are the full timestamps."""
    def ts(x):
        return f"'{x:%Y-%m-%dT%H:%M:%S}.{x.microsecond:06d}Z'"
    return {"shadow_date": f"'{to:%Y-%m-%d}'", "shadow_from": ts(frm), "shadow_to": ts(to),
            "shadow_from_time": ts(frm), "shadow_to_time": ts(to)}


def fill(text: str, values: dict) -> str:
    for k, v in values.items():
        text = text.replace("{" + k + "}", v)
    return text


def covered(state_path: Path, frm, to):
    """Is [frm, to] fully in QuestDB according to the bridge's coverage? Returns
    (frm, None) when it is (frm moved up to where QuestDB is complete for a
    `day` window), else (frm, reason)."""
    cov = json.loads(state_path.read_text()).get("coverage", {})
    day = cov.get(f"{frm:%Y-%m-%d}")
    if not day:
        return frm, f"the bridge has no record of {frm:%Y-%m-%d}"
    froms = [dt.datetime.fromisoformat(c["complete_from"]) for c in day.values() if c.get("complete_from")]
    if len(froms) < len(day):
        return frm, "the bridge has not received a row of every table yet"
    complete = max(froms)
    gaps = [(dt.datetime.fromisoformat(g[0]), dt.datetime.fromisoformat(g[1]))
            for c in day.values() for g in c.get("gaps", [])]
    if frm < complete:
        return frm, f"QuestDB is complete for {frm:%Y-%m-%d} only from {complete.isoformat()}"
    for g0, g1 in gaps:
        if g0 < to and g1 > frm:
            return frm, f"the bridge has a gap from {g0.isoformat()} to {g1.isoformat()}"
    return frm, None


def run_once(a, kdb, db, fetch_csv, queries, trans, params, raw_q):
    now = dt.datetime.now(dt.timezone.utc)
    frm, to = window(a, now)
    run = now.strftime("%Y%m%dT%H%M%S") + f"{now.microsecond // 1000:03d}Z"  # unique per run
    if a.bridge_state:
        if a.window == "day":  # the day as far as QuestDB has it
            cov = json.loads(a.bridge_state.read_text()).get("coverage", {}).get(f"{frm:%Y-%m-%d}", {})
            starts = [dt.datetime.fromisoformat(c["complete_from"]) for c in cov.values() if c.get("complete_from")]
            if starts and len(starts) == len(cov):
                frm = max([frm] + starts)
        frm, reason = covered(a.bridge_state, frm, to)
        if reason:
            line = {"run": run, "from": frm.isoformat(), "to": to.isoformat(), "counts": {"NOT COVERED": 1},
                    "drift": [], "reason": reason}
            with open(a.out / "history.jsonl", "a") as f:
                f.write(json.dumps(line) + "\n")
            print(json.dumps(line), flush=True)
            journal.record("shadow", "window not compared: QuestDB does not cover it", subject="migration:shadow",
                           input={"window": [frm.isoformat(), to.isoformat()]}, note=reason, status="not covered")
            return True
    rdir = a.out / run
    qv, sv = q_literals(frm, to, a.kdb_utc_offset), sql_literals(frm, to)
    results = []
    for qid in sorted(queries):
        if a.ids and qid not in a.ids:
            continue
        rec = {"id": qid}
        sql = trans.get(qid, "")
        if not sql.strip() or sql.lstrip().startswith("--skip"):
            rec.update(status="SKIP", reason="no SQL translation")
            results.append(rec)
            continue
        ref, got = rdir / "kdb" / f"{qid}.csv", rdir / "qdb" / f"{qid}.csv"
        try:
            write_q_csv(kdb.call(FN_RESULT, fill(raw_q[qid], qv)), ref)
        except (QError, ValueError) as e:
            rec.update(status="KDB ERROR", reason=str(e)[:300])
            results.append(rec)
            continue
        try:
            got.parent.mkdir(parents=True, exist_ok=True)
            fetch_csv(db, substitute(fill(sql, sv), params), got)
            rec.update(compare(ref, got, queries[qid]["ordered"], 200, queries[qid].get("float_rel")))
        except Exception as e:  # noqa: BLE001 - every failure is a result
            rec.update(status="ERROR", reason=str(e)[:300])
        results.append(rec)
    drift = [r for r in results if r["status"] not in ("PASS", "SKIP")]
    rdir.mkdir(parents=True, exist_ok=True)
    (rdir / "results.jsonl").write_text("".join(json.dumps(r) + "\n" for r in results))
    line = {"run": run, "from": frm.isoformat(), "to": to.isoformat(),
            "counts": {s: sum(r["status"] == s for r in results) for s in sorted({r["status"] for r in results})},
            "drift": [r["id"] for r in drift]}
    with open(a.out / "history.jsonl", "a") as f:
        f.write(json.dumps(line) + "\n")
    print(json.dumps(line), flush=True)
    for r in drift:
        print("DRIFT", json.dumps(r), flush=True)
        journal.record("shadow", "kdb+ and QuestDB differ on the live window", subject=f"query:{r['id']}",
                       input={"window": [frm.isoformat(), to.isoformat()]}, status=f"shadow {r['status']}",
                       evidence=r)
    journal.record("shadow", "shadow comparison run", subject="migration:shadow",
                   input={"window": [frm.isoformat(), to.isoformat()], "queries": len(results)},
                   evidence=line["counts"], status="no drift" if not drift else f"{len(drift)} drifted")
    return not drift


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--kdb", required=True, type=kdb_address)
    p.add_argument("--queries", type=Path, required=True)
    p.add_argument("--translations", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--ids", type=parse_ids)
    p.add_argument("--params", type=Path)
    p.add_argument("--lag", type=seconds, default="2m", help="leave out the last N: ticks still in flight")
    p.add_argument("--window", default="day", help="15m, 1h, ... or day (since midnight UTC)")
    p.add_argument("--every", type=seconds, help="repeat every N (e.g. 15m); default: run once")
    p.add_argument("--runs", type=int, help="with --every, stop after N runs")
    p.add_argument("--to", help="fixed window end (UTC, ISO), for a re-run or a test")
    p.add_argument("--kdb-utc-offset", type=float, default=0.0, help="hours kdb+ time is ahead of UTC")
    p.add_argument("--bridge-state", type=Path,
                   help="the bridge's bridge_state.json: compare only windows QuestDB fully holds")
    p.add_argument("--host", help="QuestDB: host:port or connect string")
    a = p.parse_args()
    if a.window != "day":
        seconds(a.window)
    from kdbmig.qwp import connect as qdb_connect, fetch_csv
    queries = load_queries(a.queries)
    raw_q = {str(json.loads(x)["id"]): json.loads(x)["q"] for x in a.queries.read_text().splitlines() if x.strip()}
    trans = load_translations(a.translations)
    params = load_params(a.params)
    a.out.mkdir(parents=True, exist_ok=True)
    ok, n = True, 0
    with connect(a.kdb) as kdb, qdb_connect(a.host) as db:
        while True:
            ok = run_once(a, kdb, db, fetch_csv, queries, trans, params, raw_q)
            n += 1
            if not a.every or (a.runs and n >= a.runs):
                break
            time.sleep(a.every)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
