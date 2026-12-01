#!/usr/bin/env python3
"""Load KX's NYSE TAQ Parquet (pysrc/taqToParquet output) into QuestDB.

Runs server-side SQL over QuestDB's REST endpoint: CREATE TABLE, then
INSERT INTO ... SELECT FROM read_parquet(...). No rows pass through this
script. Rows are inserted in Parquet file order, so rows with equal
timestamps keep the source order (matches KX's `ORDER BY time, rowid`).

Mapping (kdb / KX Parquet -> QuestDB):
  time (timespan since midnight, LONG ns in Parquet) + partition date
      -> time TIMESTAMP_NS, designated. TAQ times are America/New_York local
         wall clock; stored as-is, like kdb and the DuckDB reference.
  other timespans (participantTimestamp, ...) -> TIMESTAMP_NS, nulls kept
  sym, ex, cond, stop, source, indicator chars -> SYMBOL
  real -> FLOAT, int -> INT, long -> LONG, boolean -> BOOLEAN

Usage: python3 load_questdb.py --date 20260701 [--host localhost:9000]
           [--root tiny/parquet/rowgroup] [--index posting|none] [--replace]
Paths are relative to the server's cairo.sql.copy.root (/taq here).
"""
import argparse
import datetime as dt
import json
import sys
import urllib.parse
import urllib.request

TRADE_COLS = [
    # (name, questdb type, kind) kind: ts = timespan -> TIMESTAMP_NS, sym = SYMBOL
    ("ex", "SYMBOL", "sym"),
    ("sym", "SYMBOL", "sym"),
    ("cond", "SYMBOL", "sym"),
    ("size", "FLOAT", None),
    ("price", "FLOAT", None),
    ("stop", "SYMBOL", "sym"),
    ("corr", "INT", None),
    ("seq", "INT", None),
    ("tradeId", "LONG", None),
    ("source", "SYMBOL", "sym"),
    ("tradeReportingFacility", "SYMBOL", "sym"),
    ("participantTimestamp", "TIMESTAMP_NS", "ts"),
    ("tradeReportingFacilityTRFTimestamp", "TIMESTAMP_NS", "ts"),
    ("tradeThroughExemptIndicator", "BOOLEAN", None),
]

QUOTE_COLS = [
    ("ex", "SYMBOL", "sym"),
    ("sym", "SYMBOL", "sym"),
    ("bid", "FLOAT", None),
    ("bsize", "INT", None),
    ("ask", "FLOAT", None),
    ("asize", "INT", None),
    ("cond", "SYMBOL", "sym"),
    ("seq", "INT", None),
    ("nationalBBOIndicator", "SYMBOL", "sym"),
    ("finraBBOIndicator", "SYMBOL", "sym"),
    ("finraADFMpidIndicator", "SYMBOL", "sym"),
    ("corr", "SYMBOL", "sym"),
    ("source", "SYMBOL", "sym"),
    ("retailInterestIndicator", "SYMBOL", "sym"),
    ("shortSaleRestrictionIndicator", "SYMBOL", "sym"),
    ("LULDBBOIndicator", "SYMBOL", "sym"),
    ("SIPGeneratedMessageIdentifier", "SYMBOL", "sym"),
    ("nationalBBOLULDIndicator", "SYMBOL", "sym"),
    ("participantTimestamp", "TIMESTAMP_NS", "ts"),
    ("FINRAADFTimestamp", "TIMESTAMP_NS", "ts"),
    ("FINRAADFMarketParticipantQuoteIndicator", "SYMBOL", "sym"),
    ("securityStatusIndicator", "SYMBOL", "sym"),
]


def sql(host: str, query: str) -> dict:
    url = f"http://{host}/exec?" + urllib.parse.urlencode({"query": query})
    try:
        with urllib.request.urlopen(url, timeout=3600) as r:
            body = json.load(r)
    except urllib.error.HTTPError as e:
        body = json.load(e)
    if "error" in body:
        sys.exit(f"QuestDB error: {body['error']}\n  in: {query[:300]}")
    return body


def create(table: str, cols, index: str) -> str:
    defs = ["time TIMESTAMP_NS"]
    for name, typ, _ in cols:
        d = f"{name} {typ}"
        if name == "sym" and index == "posting":
            d += " INDEX TYPE POSTING"
        defs.append(d)
    return (f"CREATE TABLE {table} (\n  " + ",\n  ".join(defs)
            + "\n) TIMESTAMP(time) PARTITION BY DAY")


def insert(table: str, cols, path: str, day_ns: int) -> str:
    exprs = [f"CAST({day_ns} + time AS TIMESTAMP_NS)"]
    for name, typ, kind in cols:
        if kind == "ts":
            exprs.append(f"CAST({day_ns} + {name} AS TIMESTAMP_NS)")
        elif kind == "sym":
            exprs.append(f"CAST({name} AS SYMBOL)")
        else:
            exprs.append(name)
    return (f"INSERT INTO {table} SELECT " + ", ".join(exprs)
            + f" FROM read_parquet('{path}')")


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--date", required=True, help="YYYYMMDD")
    p.add_argument("--host", default="localhost:9000")
    p.add_argument("--root", default="tiny/parquet/rowgroup")
    p.add_argument("--index", choices=["posting", "none"], default="posting")
    p.add_argument("--replace", action="store_true", help="drop existing tables first")
    p.add_argument("--timebuckets", help="path to the benchmark's timeBuckets.txt")
    p.add_argument("--only", help="comma-separated tables to load (default all)")
    a = p.parse_args()

    day = dt.datetime.strptime(a.date, "%Y%m%d").replace(tzinfo=dt.timezone.utc)
    day_ns = int(day.timestamp()) * 1_000_000_000
    part = f"date={day:%Y-%m-%d}/part-0.parquet"
    only = set(a.only.split(",")) if a.only else None

    def want(t):
        return only is None or t in only

    # Reference tables: no timestamp, kept as plain (non-partitioned) tables.
    for table, path in (("exnames", f"{a.root}/exnames.parquet"),
                        ("master", f"{a.root}/master/{part}")):
        if not want(table):
            continue
        if a.replace:
            sql(a.host, f"DROP TABLE IF EXISTS {table}")
        sql(a.host, f"CREATE TABLE {table} AS (SELECT * FROM read_parquet('{path}'))")
        for col in ("sym", "ex"):
            if col in [c["name"] for c in sql(a.host, f"SELECT * FROM {table} LIMIT 0")["columns"]]:
                sql(a.host, f"ALTER TABLE {table} ALTER COLUMN {col} TYPE SYMBOL")
        n = sql(a.host, f"SELECT count() FROM {table}")["dataset"][0][0]
        print(f"{table}: {n} rows")

    # kdb's timeBuckets dict (bucket name -> time of day), from the benchmark
    # parameter file, as a table with a designated timestamp on the data date.
    if a.timebuckets and want("timeBuckets"):
        if a.replace:
            sql(a.host, "DROP TABLE IF EXISTS timeBuckets")
        sql(a.host, "CREATE TABLE timeBuckets (bound TIMESTAMP_NS, bucket SYMBOL) "
                    "TIMESTAMP(bound) PARTITION BY DAY")
        rows = []
        for line in open(a.timebuckets, encoding="utf-8"):
            if "=" in line:
                name, span = (x.strip() for x in line.split("=", 1))
                h, m, s = span[2:].split(":")
                ns = day_ns + ((int(h) * 60 + int(m)) * 60) * 1_000_000_000 + round(float(s) * 1e9)
                rows.append(f"(CAST({ns} AS TIMESTAMP_NS), '{name}')")
        sql(a.host, "INSERT INTO timeBuckets VALUES " + ", ".join(rows))
        sql(a.host, "SELECT wait_wal_table('timeBuckets')")
        n = sql(a.host, "SELECT count() FROM timeBuckets")["dataset"][0][0]
        print(f"timeBuckets: {n} rows")

    for table, cols in (("trade", TRADE_COLS), ("quote", QUOTE_COLS)):
        if not want(table):
            continue
        path = f"{a.root}/{table}/{part}"
        src = sql(a.host, f"SELECT count() FROM read_parquet('{path}')")["dataset"][0][0]
        if a.replace:
            sql(a.host, f"DROP TABLE IF EXISTS {table}")
        sql(a.host, create(table, cols, a.index))
        t0 = dt.datetime.now()
        sql(a.host, insert(table, cols, path, day_ns))
        sql(a.host, f"SELECT wait_wal_table('{table}')")
        n = sql(a.host, f"SELECT count() FROM {table}")["dataset"][0][0]
        secs = (dt.datetime.now() - t0).total_seconds()
        status = "OK" if n == src else "MISMATCH"
        print(f"{table}: {n} rows (parquet {src}) {status}, {secs:.1f}s")
        if n != src:
            sys.exit(1)


if __name__ == "__main__":
    main()
