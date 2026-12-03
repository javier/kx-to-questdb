#!/usr/bin/env python3
"""List, and on request drop, the migration's scratch objects in QuestDB.

Everything the plugin creates for checking rather than for the customer is
named kdbmig_*: replay's live tables and views (kdbmig_rt_*), copies a
write-back port writes to during validation (kdbmig_<table>), scratch
checks. export_schema.py leaves them out of schema.sql; this lists them and,
with --drop, drops them: materialized views first, then views, then tables.
Nothing else is ever touched.

With --translations, it also lists write-back ports whose TABLE is still a
kdbmig_ name (set for validation): before handover each must write to the
real table, or the job would write into a scratch table in production.

Usage: python3 cleanup.py [--host H] [--drop] [--translations translations]
Exit 1 when a port still targets a kdbmig_ table.
"""
import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from kdbmig import journal  # noqa: E402
from kdbmig.qdb import exec_sql, ident  # noqa: E402

PREFIX = "kdbmig_"


def scratch(host):
    def names(sql):
        return [r[0] for r in exec_sql(host, sql).get("dataset", []) if r[0].lower().startswith(PREFIX)]
    mviews = names("SELECT view_name FROM materialized_views()")
    views = names("SELECT view_name FROM views()")
    tables = [t for t in names("SELECT table_name FROM tables()") if t not in mviews and t not in views]
    return [("MATERIALIZED VIEW", n) for n in mviews] + [("VIEW", n) for n in views] + [("TABLE", n) for n in tables]


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--host", help="host:port or connect string (default $QDB_CLIENT_CONF, else localhost:9000)")
    p.add_argument("--drop", action="store_true", help="drop them (ask the user first)")
    p.add_argument("--translations", type=Path, help="also check write-back ports' TABLE constants")
    a = p.parse_args()
    ports = []
    if a.translations:
        for f in sorted(a.translations.glob("*.py")):
            m = re.search(r"^TABLE\s*=\s*[\"'](kdbmig_\w+)[\"']", f.read_text(), re.M)
            if m:
                ports.append((f.name, m.group(1)))
                print(f"PORT {f.name} still writes to {m.group(1)}: set TABLE to the real table before handover")
        if ports:
            journal.record("finish", "write-back ports still target scratch tables", subject="migration:cleanup",
                           output=[f"{n}: {t}" for n, t in ports], status="to fix before handover")
    objs = scratch(a.host)
    if not objs:
        print("cleanup: no kdbmig_ objects")
        sys.exit(1 if ports else 0)
    for kind, name in objs:
        print(f"{kind} {name}")
        if a.drop:
            exec_sql(a.host, f"DROP {kind} {ident(name)}")
    print(f"cleanup: {len(objs)} kdbmig_ object(s) " + ("dropped" if a.drop else "found; --drop to drop them"))
    journal.record("finish", "drop the migration's scratch objects" if a.drop else "list the scratch objects",
                   subject="migration:cleanup", output=[f"{k} {n}" for k, n in objs],
                   status="dropped" if a.drop else "listed")
    sys.exit(1 if ports else 0)


if __name__ == "__main__":
    main()
