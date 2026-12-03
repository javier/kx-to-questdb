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

Two things are done to QuestDB's output before it is written:
- Objects named kdbmig_* are left out: the plugin's own scratch objects
  (replay's kdbmig_rt_ tables, validation copies), not part of the
  migrated schema. The header lists them; `cleanup.py` drops them.
- In CREATE TABLE statements every column name is double-quoted (column
  lines, timestamp(...), DEDUP ... KEYS(...), INCLUDE (...)). QuestDB 10.2
  prints names that are SQL keywords bare (`limit DOUBLE`), and the same
  server then rejects the statement. Each CREATE TABLE is then replayed
  under a scratch name and dropped; a statement that does not replay is
  marked in the file and the exit code is 1.

Usage:
  uv run export_schema.py --out schema.sql [--include ALL|SCHEMA|ACL|TABLES,VIEWS,...] [--host H]
       [--no-check]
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


SCRATCH = "kdbmig_"
OBJECT = re.compile(r"CREATE\s+(?:MATERIALIZED\s+VIEW|LIVE\s+VIEW|VIEW|TABLE)\s+(?:IF\s+NOT\s+EXISTS\s+)?"
                    r"(['\"]?)([^'\"\s(]+)\1", re.I)


def q(name: str) -> str:
    name = name.strip()
    return name if name.startswith('"') else '"' + name.strip("'") + '"'


def quote_table(stmt: str) -> str:
    """Double-quote every column name in a CREATE TABLE from SHOW CREATE."""
    stmt = re.sub(r"(?m)^(\s+)([^\s\"(),]+)(\s+[A-Z])", lambda m: m.group(1) + q(m.group(2)) + m.group(3), stmt)
    stmt = re.sub(r"(?i)(timestamp\s*\()([^)]+)(\))", lambda m: m.group(1) + q(m.group(2)) + m.group(3), stmt)
    for kw in ("KEYS", "INCLUDE"):
        stmt = re.sub(rf"(?i)({kw}\s*\()([^)]+)(\))",
                      lambda m: m.group(1) + ",".join(q(c) for c in m.group(2).split(",")) + m.group(3), stmt)
    return stmt


def check_table(db, stmt: str):
    """Replay a CREATE TABLE under a scratch name; returns the error or None."""
    m = OBJECT.match(stmt)
    test = stmt[:m.start(2) - len(m.group(1))] + f"'{SCRATCH}schema_check'" + stmt[m.end(2) + len(m.group(1)):]
    try:
        db.execute(f"DROP TABLE IF EXISTS '{SCRATCH}schema_check'")
        db.execute(test.rstrip(";"))
        db.execute(f"DROP TABLE '{SCRATCH}schema_check'")
    except Exception as e:  # noqa: BLE001 - the server's message is the result
        return str(e).splitlines()[0][:300]
    return None


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--include", default="ALL")
    p.add_argument("--host", help="host:port or connect string (default $QDB_CLIENT_CONF, else localhost:9000)")
    p.add_argument("--no-check", action="store_true", help="do not replay the CREATE TABLE statements")
    a = p.parse_args()
    sql = f"SHOW CREATE DATABASE {clause(a.include)}"
    scratch, failed = [], {}
    with connect(a.host) as db:
        build = db.query("SELECT build() b").to_arrow().column(0)[0].as_py()
        raw = [s.strip() for s in db.query(sql).to_arrow().column("ddl").to_pylist() if s and s.strip()]
        ddl = []
        for s in raw:
            m = OBJECT.match(s)
            if m and m.group(2).lower().startswith(SCRATCH):
                scratch.append(m.group(2))
                continue
            if m and re.match(r"CREATE\s+TABLE", s, re.I):
                s = quote_table(s)
                err = None if a.no_check else check_table(db, s)
                if err:
                    failed[m.group(2)] = err
                    s = f"-- DOES NOT REPLAY on {build}: {err}\n{s}"
            ddl.append(s)
    kinds = {}
    for s in ddl:
        m = re.match(r"(?:--[^\n]*\n)?(CREATE\s+(?:MATERIALIZED\s+VIEW|LIVE\s+VIEW|VIEW|TABLE|USER|GROUP|SERVICE\s+ACCOUNT)"
                     r"|GRANT|ADD\s+USER|ALTER)", s, re.I)
        k = re.sub(r"\s+", " ", m.group(1).upper()) if m else "OTHER"
        kinds[k] = kinds.get(k, 0) + 1
    now = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    head = [f"-- QuestDB schema after the kdb+ migration, written by kdbmig export_schema.py",
            f"-- {sql}", f"-- server: {build}", f"-- at: {now}",
            "-- " + ", ".join(f"{k}: {v}" for k, v in sorted(kinds.items())),
            "-- Column names in CREATE TABLE are double-quoted: QuestDB prints SQL keywords bare,",
            "-- which it then rejects." + ("" if a.no_check else
                                         " Every CREATE TABLE was replayed under a scratch name on this server."),
            *([f"-- Left out, the migration's scratch objects (kdbmig cleanup drops them): {', '.join(scratch)}"]
              if scratch else []),
            *([f"-- {len(failed)} CREATE TABLE statement(s) DO NOT REPLAY: {', '.join(failed)}"] if failed else []),
            "-- Replay in this order on an empty instance; it holds no data.", ""]
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text("\n".join(head) + "\n" + "\n\n".join(s if s.endswith(";") else s + ";" for s in ddl) + "\n")
    print(f"{a.out}: {len(ddl)} statements ({', '.join(f'{k} {v}' for k, v in sorted(kinds.items()))})"
          + (f"; left out {len(scratch)} scratch object(s)" if scratch else "")
          + (f"; DOES NOT REPLAY: {failed}" if failed else ""))
    journal.record("finish", "export the final QuestDB schema", subject="migration:schema", input=sql,
                   output=journal.file_ref(a.out),
                   evidence={"server": build, "statements": kinds, "scratch_left_out": scratch,
                             "does_not_replay": failed},
                   status="exported" if not failed else "exported, does not replay")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
