#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["questdb>=4", "pyarrow>=15"]
# ///
"""Tickerplant replacement demo: replay a window of NYSE TAQ ticks through a
QWP sender into live tables, as a kdb feed handler would publish to a
tickerplant, and let materialized views do what an RDB serves.

kdb+                          QuestDB (this script)
feed handler -> .u.upd        QWP sender.row(...) per tick
tickerplant log               WAL (durable on commit)
RDB `trade`, `quote`          rt_trade, rt_quote (same schema as history)
RDB bars / last quote         rt_bars_1m (SAMPLE BY 1m), rt_last_quote
                              (passthrough view, EXPIRE ROWS KEEP LATEST)
end of day                    nothing: partitions roll by timestamp

Ticks from trade and quote are merged by time; ties keep file order within
each table (the order a tickerplant would see them).

--verify (default on, needs --rebase none) compares rt_trade and rt_quote
with the historical trade and quote tables for the same window, row by row
and in order, using the harness comparison.

Usage: uv run tick_replay.py --date 20260701 --start 09:30 --end 09:35
          [--speed 0] [--rebase none|now] [--host localhost:9000]
--speed N replays at N x real time; 0 sends as fast as possible.
"""
import argparse
import datetime as dt
import heapq
import json
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.dataset as ds
import questdb
from questdb import TimestampNanos

sys.path.insert(0, str(Path(__file__).resolve().parent))
from load_questdb import QUOTE_COLS, TRADE_COLS  # noqa: E402
from harness import compare  # noqa: E402


def http_sql(host: str, q: str) -> dict:
    url = f"http://{host}/exec?" + urllib.parse.urlencode({"query": q})
    with urllib.request.urlopen(url, timeout=600) as r:
        body = json.load(r)
    if "error" in body:
        sys.exit(f"QuestDB error: {body['error']}\n  in: {q[:200]}")
    return body


def export(host: str, q: str, out: Path) -> None:
    url = f"http://{host}/exp?" + urllib.parse.urlencode({"query": q})
    with urllib.request.urlopen(url, timeout=3600) as r, open(out, "wb") as f:
        while chunk := r.read(1 << 20):
            f.write(chunk)


def hhmm_ns(s: str) -> int:
    h, m = s.split(":")
    return (int(h) * 60 + int(m)) * 60 * 1_000_000_000


def read_window(root: Path, table: str, day: dt.date, lo: int, hi: int) -> pa.Table:
    path = root / table / f"date={day:%Y-%m-%d}" / "part-0.parquet"
    d = ds.dataset(path)
    t = pc.field("time").cast(pa.int64())
    tbl = d.to_table(filter=(t >= lo) & (t <= hi))
    return tbl


def ticks(tbl: pa.Table, table: str, cols, day_ns: int, shift: int):
    """Yield (ts, table_order, row_index, table, symbols, columns) per row."""
    data = {name: tbl.column(name).to_pylist() for name, _, kind in cols if kind != "ts"}
    times = tbl.column("time").cast(pa.int64()).to_pylist()
    span = {name: tbl.column(name).cast(pa.int64()).to_pylist()
            for name, _, kind in cols if kind == "ts"}
    order = 0 if table == "rt_trade" else 1
    for i, t in enumerate(times):
        syms, vals = {}, {}
        for name, typ, kind in cols:
            if kind == "ts":
                v = span[name][i]
                if v is not None:
                    vals[name] = TimestampNanos(day_ns + v + shift)
            else:
                v = data[name][i]
                if v is None:
                    continue
                if kind == "sym":
                    syms[name] = v
                else:
                    vals[name] = v
        yield (day_ns + t + shift, order, i, table, syms, vals)


def setup(host: str) -> None:
    for v in ("rt_bars_1m", "rt_last_quote"):
        http_sql(host, f"DROP MATERIALIZED VIEW IF EXISTS {v}")
    for t in ("rt_trade", "rt_quote"):
        http_sql(host, f"DROP TABLE IF EXISTS {t}")
    http_sql(host, "CREATE TABLE rt_trade (LIKE trade)")
    http_sql(host, "CREATE TABLE rt_quote (LIKE quote)")
    http_sql(host, """CREATE MATERIALIZED VIEW rt_bars_1m AS (
        SELECT time, sym, first(price) AS open, max(price) AS high, min(price) AS low,
               last(price) AS close, sum(size::double) AS volume, count() AS trades
        FROM rt_trade SAMPLE BY 1m) PARTITION BY DAY""")
    http_sql(host, """CREATE MATERIALIZED VIEW rt_last_quote AS (
        SELECT time, sym, bid, ask, bsize, asize, ex FROM rt_quote
        ) EXPIRE ROWS KEEP LATEST ON time PARTITION BY sym""")


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--date", required=True)
    p.add_argument("--start", default="09:30")
    p.add_argument("--end", default="09:35")
    p.add_argument("--speed", type=float, default=0)
    p.add_argument("--rebase", choices=["none", "now"], default="none")
    p.add_argument("--host", default="localhost:9000")
    p.add_argument("--root", type=Path, default=Path("/data/taq/tiny/parquet/rowgroup"))
    p.add_argument("--workdir", type=Path, default=Path("/data/replay"))
    a = p.parse_args()

    day = dt.datetime.strptime(a.date, "%Y%m%d").date()
    day_ns = int(dt.datetime(day.year, day.month, day.day, tzinfo=dt.timezone.utc).timestamp()) * 10**9
    lo, hi = hhmm_ns(a.start), hhmm_ns(a.end)
    shift = 0 if a.rebase == "none" else time.time_ns() - (day_ns + lo)

    trade = read_window(a.root, "trade", day, lo, hi)
    quote = read_window(a.root, "quote", day, lo, hi)
    print(f"window {a.start}-{a.end}: {trade.num_rows} trades, {quote.num_rows} quotes", flush=True)

    setup(a.host)
    stream = heapq.merge(ticks(trade, "rt_trade", TRADE_COLS, day_ns, shift),
                         ticks(quote, "rt_quote", QUOTE_COLS, day_ns, shift),
                         key=lambda x: (x[0], x[1], x[2]))
    t0_wall = time.perf_counter()
    first_ts = None
    sent = 0
    with questdb.connect(f"ws::addr={a.host};") as db, db.sender() as sender:
        for ts, _, _, table, syms, vals in stream:
            if a.speed > 0:
                if first_ts is None:
                    first_ts = ts
                due = (ts - first_ts) / 1e9 / a.speed
                lag = due - (time.perf_counter() - t0_wall)
                if lag > 0:
                    time.sleep(lag)
            sender.row(table, symbols=syms, columns=vals, at=TimestampNanos(ts))
            sent += 1
        sender.flush(wait=True)
    secs = time.perf_counter() - t0_wall
    print(f"sent {sent} ticks in {secs:.1f}s ({sent / secs:,.0f} ticks/s)", flush=True)

    for t in ("rt_trade", "rt_quote"):
        http_sql(a.host, f"SELECT wait_wal_table('{t}')")
    n_t = http_sql(a.host, "SELECT count() FROM rt_trade")["dataset"][0][0]
    n_q = http_sql(a.host, "SELECT count() FROM rt_quote")["dataset"][0][0]
    print(f"rt_trade {n_t} rows, rt_quote {n_q} rows", flush=True)

    ok = n_t == trade.num_rows and n_q == quote.num_rows
    if a.rebase == "none":
        a.workdir.mkdir(parents=True, exist_ok=True)
        win = f"time BETWEEN '{day}T{a.start}:00' AND '{day}T{a.end}:00'"
        for live, hist in (("rt_trade", "trade"), ("rt_quote", "quote")):
            fl, fh = a.workdir / f"{live}.csv", a.workdir / f"{hist}.csv"
            export(a.host, f"SELECT * FROM {live}", fl)
            export(a.host, f"SELECT * FROM {hist} WHERE {win}", fh)
            res = compare(fh, fl, ordered=True, unordered_limit_mb=500)
            print(f"verify {live} vs {hist}: {json.dumps(res)}", flush=True)
            ok = ok and res["status"] == "PASS"
    time.sleep(2)  # immediate refresh is asynchronous
    bars = http_sql(a.host, "SELECT count() FROM rt_bars_1m")["dataset"][0][0]
    last = http_sql(a.host, "SELECT count() FROM rt_last_quote")["dataset"][0][0]
    syms = http_sql(a.host, "SELECT count_distinct(sym) FROM rt_quote")["dataset"][0][0]
    print(f"rt_bars_1m {bars} rows; rt_last_quote {last} rows for {syms} quoted symbols", flush=True)
    print("RESULT " + ("OK" if ok else "MISMATCH"), flush=True)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
