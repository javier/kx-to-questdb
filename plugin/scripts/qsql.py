#!/usr/bin/env python3
"""Run one SQL statement on QuestDB and print a few rows: the translator's
way to check syntax, column names and plausible values. It never reads
reference outputs.

Usage: python3 qsql.py "SQL" [--host localhost:9000] [--params params.json]
          [--limit 10] [--explain]
Placeholders {name} are filled from --params like the harness does.
Reads over REST, which prints an infinite double (q 0w) as null; the harness
reads over QWP and sees it.
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from harness import load_params, substitute  # noqa: E402
from kdbmig.qdb import QdbError, exec_sql  # noqa: E402


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("sql")
    p.add_argument("--host", help="host:port or connect string (default $QDB_CLIENT_CONF, else localhost:9000)")
    p.add_argument("--params", type=Path)
    p.add_argument("--limit", type=int, default=10)
    p.add_argument("--explain", action="store_true")
    a = p.parse_args()
    sql = substitute(a.sql, load_params(a.params))
    if a.explain:
        sql = "EXPLAIN " + sql
    try:
        body = exec_sql(a.host, sql, timeout=600)
    except QdbError as e:
        print(f"ERROR {e}")
        sys.exit(1)
    cols = body.get("columns", [])
    print(" | ".join(f"{c['name']}:{c['type']}" for c in cols))
    for row in body.get("dataset", [])[: a.limit]:
        print(" | ".join("null" if v is None else str(v) for v in row))
    print(f"({body.get('count', 0)} rows)")


if __name__ == "__main__":
    main()
