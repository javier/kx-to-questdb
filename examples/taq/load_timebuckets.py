#!/usr/bin/env python3
"""Load the TAQ benchmark's timeBuckets dictionary (bucket name -> time of
day, from artifacts/parameters/<size>/timeBuckets.txt) as a table with a
designated timestamp on the data date, so q `bin` lookups become ASOF JOINs.

Usage: python3 load_timebuckets.py TIMEBUCKETS.txt YYYY-MM-DD [--host localhost:9000]
"""
import argparse
import datetime as dt
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "plugin" / "scripts"))
from kdbmig.qdb import exec_sql, scalar, wait_wal  # noqa: E402
from kdbmig.qtypes import parse_temporal  # noqa: E402

p = argparse.ArgumentParser()
p.add_argument("file", type=Path)
p.add_argument("date")
p.add_argument("--host", default="localhost:9000")
a = p.parse_args()
day_ns = (dt.date.fromisoformat(a.date) - dt.date(1970, 1, 1)).days * 86_400 * 10**9
rows = []
for line in a.file.read_text().splitlines():
    if "=" in line:
        name, span = (x.strip() for x in line.split("=", 1))
        rows.append(f"(CAST({day_ns + parse_temporal(span)[1]} AS TIMESTAMP_NS), '{name}')")
exec_sql(a.host, "DROP TABLE IF EXISTS timeBuckets")
exec_sql(a.host, "CREATE TABLE timeBuckets (bound TIMESTAMP_NS, bucket SYMBOL) TIMESTAMP(bound) PARTITION BY DAY")
exec_sql(a.host, "INSERT INTO timeBuckets VALUES " + ", ".join(rows))
wait_wal(a.host, "timeBuckets")
print(f"timeBuckets: {scalar(a.host, 'SELECT count() FROM timeBuckets')} rows")
