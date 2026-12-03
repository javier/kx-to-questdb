#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12"
# dependencies = ["questdb==6.1.0", "pyarrow==26.0.1", "numpy==2.5.5"]
# ///
"""Tickerplant replacement check: replay a time window of exported ticks
through a QWP sender into live tables, the way feed handlers would publish
to a tickerplant, then compare the live tables with the loaded history.

kdb+                          QuestDB
feed handler -> .u.upd        QWP sender.row(...) per tick
tickerplant log               WAL (durable on commit)
RDB tables                    <prefix><table> (CREATE TABLE ... (LIKE <table>))
RDB-side state, CEP           materialized views (--views FILE)
end of day                    nothing: partitions roll by timestamp

Ticks of all chosen tables are merged by designated timestamp; ties keep
file order within a table and the order of --tables between tables.
Conversions come from manifest.json, so any schema replays.

--views FILE holds CREATE MATERIALIZED VIEW statements separated by ';'.
{prefix} in it becomes the live table prefix. They are created after the
live tables and dropped first on rerun (DROP MATERIALIZED VIEW IF EXISTS of
every view named in the file).

Usage: uv run replay.py --manifest manifest.json --tables trade,quote
          --from 2026-07-01T09:30 --to 2026-07-01T10:00 [--prefix kdbmig_rt_]
          [--views views.sql] [--speed 0] [--no-verify] [--host localhost:9000]
--speed N replays at N x real time; 0 sends as fast as possible.
"""
import argparse
import datetime as dt
import heapq
import json
import re
import sys
import tempfile
import time
import uuid
from pathlib import Path

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq
import numpy as np
import questdb
from questdb import DateMillis, TimestampMicros, TimestampNanos

sys.path.insert(0, str(Path(__file__).resolve().parent))
from kdbmig import journal  # noqa: E402
from kdbmig.compare import compare  # noqa: E402
from kdbmig.qdb import exec_sql, ident, literal, scalar, wait_wal  # noqa: E402
from kdbmig.qwp import connect, fetch_csv  # noqa: E402
from verify_load import convert  # noqa: E402

DAY_NS = 86_400 * 10**9


def parse_ts(s: str) -> int:
    d = dt.datetime.fromisoformat(s.replace("Z", ""))
    return int(d.replace(tzinfo=dt.timezone.utc).timestamp()) * 10**9 + d.microsecond * 1000


def designated_ns(tbl, col, date):
    """Designated timestamp of every row in ns."""
    v = convert(tbl.column(col["name"]), col, date)
    unit = {"TIMESTAMP_NS": 1, "TIMESTAMP": 1000, "DATE": 10**6}[col["target"]]
    return pc.multiply(v, unit) if unit != 1 else v


def to_python(arr, col, date):
    """Column values as QWP expects them, per target type."""
    target = col["target"]
    if target in ("TIMESTAMP_NS", "TIMESTAMP", "DATE"):
        v = convert(arr, col, date).to_pylist()
        mk = {"TIMESTAMP_NS": TimestampNanos, "TIMESTAMP": TimestampMicros, "DATE": DateMillis}[target]
        return [None if x is None else mk(x) for x in v]
    if pa.types.is_dictionary(arr.type):
        arr = arr.cast(arr.type.value_type)
    if col["conv"] in ("u8_from_i8", "scale") or pa.types.is_duration(arr.type) or pa.types.is_time(arr.type):
        arr = convert(arr, col, date)
    if target == "UUID":
        return [None if x is None else uuid.UUID(x) for x in arr.cast(pa.string()).to_pylist()]
    if target.endswith("[]"):
        return [None if x is None else np.array(x, dtype=np.float64) for x in arr.to_pylist()]
    return arr.to_pylist()


def ticks(name, live, t, order, root, lo, hi, shift):
    cols = t["columns"]
    dcol = next(c for c in cols if c["name"] == t["designated"])
    if dcol.get("synthetic"):
        sys.exit(f"{name}: no time column of its own ({dcol['name']} was added at load): "
                 f"reference data, not a feed; it is not replayed")
    for f in t["files"]:
        date = f.get("date")
        if date:
            day = parse_ts(date + "T00:00")
            if day + DAY_NS <= lo or day > hi:
                continue
        tbl = pq.read_table(root / (f.get("staged") or f["path"]))
        ts = designated_ns(tbl, dcol, date)
        mask = pc.and_(pc.greater_equal(ts, lo), pc.less_equal(ts, hi))
        tbl, ts = tbl.filter(mask), ts.filter(mask)
        if tbl.num_rows == 0:
            continue
        # the merge needs each stream in time order; Arrow's sort is stable,
        # so rows with equal timestamps keep export order, as in the bulk load
        order = pc.sort_indices(ts)
        tbl, ts = tbl.take(order), ts.take(order)
        data = {c["name"]: to_python(tbl.column(c["name"]), c, date)
                for c in cols if c["name"] != dcol["name"]}
        kinds = {c["name"]: c["target"] for c in cols}
        for i, tsv in enumerate(ts.to_pylist()):
            syms, vals = {}, {}
            for n, values in data.items():
                v = values[i]
                if v is None:
                    continue
                if kinds[n] == "SYMBOL":
                    syms[n] = v
                else:
                    vals[n] = v
            yield (tsv + shift, order, f["path"], i, live, syms, vals)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--manifest", type=Path, required=True)
    p.add_argument("--tables", required=True)
    p.add_argument("--from", dest="lo", required=True)
    p.add_argument("--to", dest="hi", required=True)
    p.add_argument("--prefix", default="kdbmig_rt_")
    p.add_argument("--views", type=Path)
    p.add_argument("--speed", type=float, default=0)
    p.add_argument("--rebase-now", action="store_true", help="shift ticks to the current time (no verify)")
    p.add_argument("--no-verify", action="store_true")
    p.add_argument("--host", help="host:port or connect string (default $QDB_CLIENT_CONF, else localhost:9000)")
    a = p.parse_args()
    m = json.loads(a.manifest.read_text())
    root = Path(m["copy_root"])
    names = a.tables.split(",")
    lo, hi = parse_ts(a.lo), parse_ts(a.hi)
    shift = time.time_ns() - lo if a.rebase_now else 0
    for n in names:
        if n not in m["tables"] or not m["tables"][n]["designated"]:
            sys.exit(f"{n}: not in the manifest or has no designated timestamp")

    text = a.views.read_text() if a.views else ""
    text = "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("--"))
    views_sql = [s.strip() for s in text.replace("{prefix}", a.prefix).split(";") if s.strip()]
    for s in views_sql:
        mv = re.search(r"(?i)CREATE\s+MATERIALIZED\s+VIEW\s+(?:IF\s+NOT\s+EXISTS\s+)?(\S+)", s)
        if mv:
            exec_sql(a.host, f"DROP MATERIALIZED VIEW IF EXISTS {mv.group(1)}")
    for n in names:
        live = a.prefix + n
        exec_sql(a.host, f"DROP TABLE IF EXISTS {ident(live)}")
        exec_sql(a.host, f"CREATE TABLE {ident(live)} (LIKE {ident(n)})")
    for s in views_sql:
        exec_sql(a.host, s)

    streams = [ticks(n, a.prefix + n, m["tables"][n], i, root, lo, hi, shift) for i, n in enumerate(names)]
    merged = heapq.merge(*streams, key=lambda x: (x[0], x[1], x[2], x[3]))
    t0 = time.perf_counter()
    first, sent = None, 0
    with connect(a.host) as db, db.sender() as sender:
        for ts, _, _, _, live, syms, vals in merged:
            if a.speed > 0:
                first = first if first is not None else ts
                lag = (ts - first) / 1e9 / a.speed - (time.perf_counter() - t0)
                if lag > 0:
                    time.sleep(lag)
            sender.row(live, symbols=syms, columns=vals, at=TimestampNanos(ts))
            sent += 1
        sender.flush(wait=True)
    secs = time.perf_counter() - t0
    print(f"sent {sent:,} ticks in {secs:.1f}s ({sent / max(secs, 1e-9):,.0f} ticks/s)", flush=True)

    ok = True
    for n in names:
        live = a.prefix + n
        wait_wal(a.host, live)
        d = ident(m["tables"][n]["designated"])
        win = f"{d} BETWEEN {literal(a.lo)} AND {literal(a.hi)}"
        n_live = scalar(a.host, f"SELECT count() FROM {ident(live)}")
        n_hist = scalar(a.host, f"SELECT count() FROM {ident(n)} WHERE {win}")
        line = {"table": n, "live_rows": n_live, "history_rows": n_hist}
        if not a.no_verify and not a.rebase_now:
            with tempfile.TemporaryDirectory() as tmp, connect(a.host) as db:
                fl, fh = Path(tmp) / "live.csv", Path(tmp) / "hist.csv"
                fetch_csv(db, f"SELECT * FROM {ident(live)}", fl)
                fetch_csv(db, f"SELECT * FROM {ident(n)} WHERE {win}", fh)
                line["verify"] = compare(fh, fl, ordered=True, unordered_limit_mb=500)
            ok = ok and line["verify"]["status"] == "PASS"
        else:
            ok = ok and n_live == n_hist
        print(json.dumps(line), flush=True)
        verified = line.get("verify", {}).get("status")
        journal.record("replay", "replay ticks over QWP into a live table", subject=f"table:{n}",
                       input={"window": [a.lo, a.hi], "history_rows": n_hist},
                       output={"live_table": live, "rows": n_live},
                       note="replaces the tickerplant path: feed handlers publish over QWP to this table",
                       status=("replay identical to history" if verified == "PASS" else
                               f"replay {verified}" if verified else
                               "replay counts match" if n_live == n_hist else "replay count mismatch"),
                       evidence=line)
    if views_sql:
        time.sleep(2)  # immediate refresh is asynchronous
        for s in views_sql:
            mv = re.search(r"(?i)CREATE\s+MATERIALIZED\s+VIEW\s+(?:IF\s+NOT\s+EXISTS\s+)?(\S+)", s)
            if mv:
                rows = scalar(a.host, f"SELECT count() FROM {mv.group(1)}")
                print(f"view {mv.group(1)}: {rows} rows")
                journal.record("replay", "create materialized view", subject=f"view:{mv.group(1)}",
                               output=s, note="replaces RDB-side state (bars, latest values) that q kept in memory",
                               status="created", evidence={"rows": rows})
    print("RESULT " + ("OK" if ok else "MISMATCH"), flush=True)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
