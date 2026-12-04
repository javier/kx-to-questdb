#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12"
# dependencies = ["questdb==6.1.0", "pyarrow==26.0.1", "numpy==2.5.5"]
# ///
"""Run one SQL statement on QuestDB and print a few rows: the translator's
way to check syntax, column names and plausible values. It never reads
reference outputs.

Reads over QWP, like the harness, and prints values the way the harness
compares them: an infinite double (q 0w) shows as Infinity, not null.

Usage: uv run qsql.py "SQL" [--host localhost:9000] [--params params.json]
          [--limit 10] [--explain]
Placeholders {name} are filled from --params like the harness does.
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from harness import load_params, substitute  # noqa: E402
from kdbmig.qwp import connect, formatter  # noqa: E402


def qtype(field) -> str:
    return (field.metadata or {}).get(b"questdb.column_type", b"").decode()


def sql_type(field) -> str:
    """The SQL type name (QWP metadata says timestamp_nanos, double_array)."""
    t = qtype(field)
    if t == "timestamp_nanos":
        return "TIMESTAMP_NS"
    if t == "double_array":
        dims = int((field.metadata or {}).get(b"questdb.array_dim", b"1"))
        return "DOUBLE" + "[]" * dims
    return t.upper() or str(field.type)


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
    rows, shown, header, fmts = 0, [], None, []
    with connect(a.host) as db:
        try:
            # batches are streamed: only the first --limit rows are formatted
            for batch in db.query(sql).iter_arrow():
                if header is None:
                    fields = list(batch.schema)
                    fmts = [formatter(f.type, qtype(f)) for f in fields]
                    header = " | ".join(f"{f.name}:{sql_type(f)}" for f in fields)
                need = a.limit - len(shown)
                if need > 0:
                    part = batch.slice(0, need)
                    cols = [[fmt(v) for v in (prep(c) if prep else c).to_pylist()]
                            for c, (prep, fmt) in zip(part.columns, fmts)]
                    shown.extend(zip(*cols))
                rows += batch.num_rows
        except Exception as e:  # noqa: BLE001 - QuestDB's error is the answer here
            print(f"ERROR {e}")
            sys.exit(1)
    if header:
        print(header)
    for r in shown:
        print(" | ".join(v if v != "" else "null" for v in r))
    more = f", first {len(shown)} shown: --limit N for more" if rows > len(shown) else ""
    print(f"({rows} rows{more})")


if __name__ == "__main__":
    main()
