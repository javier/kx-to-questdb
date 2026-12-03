#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12"
# dependencies = ["questdb==6.1.0", "pyarrow==26.0.1", "numpy==2.5.5"]
# ///
"""Write the final QuestDB schema to a file: the last step of a migration.

Runs SHOW CREATE DATABASE (QuestDB's logical, data-free dump: one replayable
statement per object, tables, views, materialized views and live views in
dependency order; on Enterprise 4.2.1 and later also users, groups, service
accounts and grants) and writes the statements, in the order returned, to a
.sql file with a header naming the server build and the time.

Usage:
  uv run export_schema.py --out schema.sql [--include ALL|SCHEMA|ACL|TABLES,VIEWS,...] [--host H]
The default is INCLUDE ALL. Replaying the file on an empty instance recreates
the structure (and, with ACL, the access control), not the data.
"""
import argparse
import datetime as dt
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from kdbmig import journal  # noqa: E402
from kdbmig.qwp import connect  # noqa: E402

CATEGORIES = {"ALL", "SCHEMA", "ACL", "TABLES", "VIEWS", "MATERIALIZED_VIEWS", "LIVE_VIEWS",
              "USERS", "GROUPS", "SERVICE_ACCOUNTS", "PERMISSIONS"}


def clause(include: str) -> str:
    cats = [c.strip().upper() for c in include.split(",") if c.strip()]
    bad = [c for c in cats if c not in CATEGORIES]
    if bad:
        sys.exit(f"--include: unknown categories {bad}; choose from {sorted(CATEGORIES)}")
    if cats in (["ALL"],):
        return "INCLUDE ALL"
    return "INCLUDE (" + ", ".join(cats) + ")"


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--include", default="ALL")
    p.add_argument("--host", help="host:port or connect string (default $QDB_CLIENT_CONF, else localhost:9000)")
    a = p.parse_args()
    sql = f"SHOW CREATE DATABASE {clause(a.include)}"
    with connect(a.host) as db:
        build = db.query("SELECT build() b").to_arrow().column(0)[0].as_py()
        ddl = [s.strip() for s in db.query(sql).to_arrow().column("ddl").to_pylist() if s and s.strip()]
    kinds = {}
    for s in ddl:
        m = re.match(r"(CREATE\s+(?:MATERIALIZED\s+VIEW|LIVE\s+VIEW|VIEW|TABLE|USER|GROUP|SERVICE\s+ACCOUNT)"
                     r"|GRANT|ADD\s+USER|ALTER)", s, re.I)
        k = re.sub(r"\s+", " ", m.group(1).upper()) if m else "OTHER"
        kinds[k] = kinds.get(k, 0) + 1
    now = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    head = [f"-- QuestDB schema after the kdb+ migration, written by kdbmig export_schema.py",
            f"-- {sql}", f"-- server: {build}", f"-- at: {now}",
            "-- " + ", ".join(f"{k}: {v}" for k, v in sorted(kinds.items())),
            "-- Replay in this order on an empty instance; it holds no data.", ""]
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text("\n".join(head) + "\n" + "\n\n".join(s if s.endswith(";") else s + ";" for s in ddl) + "\n")
    print(f"{a.out}: {len(ddl)} statements ({', '.join(f'{k} {v}' for k, v in sorted(kinds.items()))})")
    journal.record("finish", "export the final QuestDB schema", subject="migration:schema", input=sql,
                   output=journal.file_ref(a.out), evidence={"server": build, "statements": kinds},
                   status="exported")


if __name__ == "__main__":
    main()
