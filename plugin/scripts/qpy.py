#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12"
# dependencies = ["questdb==6.1.0", "pyarrow==26.0.1", "numpy==2.5.5", "pandas==3.1.1"]
# ///
"""Run one Python port (translations/<id>.py) and print a few rows: the
translator's way to try a port, like qsql.py for SQL. It never reads
reference outputs.

A write-back port (one that sets RESULT_SQL) writes to QuestDB, so it runs
only with --allow-write; it then runs twice, as the harness does, and prints
what RESULT_SQL reads back. See kdbmig/port.py for the port contract.

Usage: uv run qpy.py translations/<id>.py [--params params.json] [--limit 10]
          [--allow-write] [--host localhost:9000]
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from kdbmig.port import is_write, load, result  # noqa: E402
from kdbmig.qwp import connect, formatter  # noqa: E402


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("port", type=Path)
    p.add_argument("--host", help="host:port or connect string (default $QDB_CLIENT_CONF, else localhost:9000)")
    p.add_argument("--params", type=Path)
    p.add_argument("--limit", type=int, default=10)
    p.add_argument("--allow-write", action="store_true", help="run a write-back port (it writes to QuestDB)")
    a = p.parse_args()
    params = json.loads(a.params.read_text()) if a.params else {}
    mod = load(a.port)
    if is_write(mod) and not a.allow_write:
        sys.exit(f"{a.port.name} writes to QuestDB (it sets RESULT_SQL); rerun with --allow-write")
    with connect(a.host) as db:
        try:
            table = result(db, mod, params)
        except Exception as e:  # noqa: BLE001 - the error is the answer here
            print(f"ERROR {type(e).__name__}: {e}")
            sys.exit(1)
    if is_write(mod):
        print(f"(ran twice; RESULT_SQL: {mod.RESULT_SQL})")
    print(" | ".join(f"{f.name}:{f.type}" for f in table.schema))
    fmts = [formatter(f.type, (f.metadata or {}).get(b"questdb.column_type", b"").decode()) for f in table.schema]
    part = table.slice(0, a.limit)
    cols = [[fmt(v) for v in (prep(c) if prep else c).to_pylist()] for c, (prep, fmt) in zip(part.columns, fmts)]
    for r in zip(*cols):
        print(" | ".join(v if v != "" else "null" for v in r))
    print(f"({table.num_rows} rows)")


if __name__ == "__main__":
    main()
