# /// script
# requires-python = ">=3.12"
# dependencies = ["questdb==6.1.0", "pyarrow==26.0.1", "numpy==2.5.5"]
# ///
"""permissions.py end to end on QuestDB Enterprise: plan, apply,
entitlements and verify on two small tables, then two faults verify must
report (a group granted the base table, a view without its filter). Needs an
Enterprise instance and an admin principal (DATABASE ADMIN WITH GRANT
OPTION) in QDB_TOKEN; creates kdbmig_pt_* tables, rls_* objects, users
kdbmig_pt_alice/bob/carol, groups kdbmig_pt_desk_a/b and service account
kdbmig_pt_app, and drops them all at the end.

Run: QDB_TOKEN=... uv run tests/permissions/test_permissions.py "wss::addr=host:9000;"
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import questdb

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "plugin" / "scripts" / "permissions.py"
HOST = sys.argv[1] if len(sys.argv) > 1 else "ws::addr=localhost:9000;"
P = "kdbmig_pt_"
T, Q = P + "trade", P + "quote"
USERS = [P + "alice", P + "bob", P + "carol"]
GROUPS = {P + "desk_a": [P + "alice"], P + "desk_b": [P + "bob", P + "carol"]}
APP = P + "app"


def conf():
    tok = os.environ.get("QDB_TOKEN")
    return HOST + (f"token={tok};" if tok and "token=" not in HOST else "")


def run(cmd, spec, *extra):
    r = subprocess.run(["uv", "run", "-q", str(SCRIPT), cmd, "--spec", str(spec), *extra,
                        *(["--host", HOST] if cmd != "plan" else [])], capture_output=True, text=True)
    return r.returncode, r.stdout + r.stderr


def cleanup(db):
    for s in ([f"DROP VIEW IF EXISTS rls_{t}" for t in (T,)] + ["DROP VIEW IF EXISTS rls_my_entitlements",
              "DROP TABLE IF EXISTS rls_entitlements", f"DROP TABLE IF EXISTS {T}", f"DROP TABLE IF EXISTS {Q}"]
              + [f"DROP USER {u}" for u in USERS] + [f"DROP GROUP {g}" for g in GROUPS]
              + [f"DROP SERVICE ACCOUNT {APP}", "DROP SERVICE ACCOUNT kdbmig_rlscheck"]):
        try:
            db.execute(s)
        except Exception:  # noqa: BLE001 - absent already
            pass


def main():
    with questdb.connect(conf()) as db:
        have = {r["table_name"] for r in db.query("SELECT table_name FROM tables()").to_arrow().to_pylist()}
        if {"rls_entitlements"} & have:
            sys.exit("rls_entitlements exists on this instance: run this test on an instance without a mapping")
        cleanup(db)
        db.execute(f"CREATE TABLE {T} (ts TIMESTAMP, sym SYMBOL, px DOUBLE) TIMESTAMP(ts) PARTITION BY DAY")
        db.execute(f"CREATE TABLE {Q} (ts TIMESTAMP, sym SYMBOL, bid DOUBLE) TIMESTAMP(ts) PARTITION BY DAY")
        vals = ", ".join(f"('2026-07-01T09:{i:02d}:00', '{s}', {i}.5)" for i, s in
                         enumerate(["AAPL", "IBM", "MSFT", "AAPL", "IBM", "AAPL", "TSLA"]))
        db.execute(f"INSERT INTO {T} VALUES {vals}")
        db.execute(f"INSERT INTO {Q} VALUES ('2026-07-01T09:00:00', 'AAPL', 1.0)")
        db.query(f"SELECT wait_wal_table('{T}')").to_arrow()
        db.query(f"SELECT wait_wal_table('{Q}')").to_arrow()
        try:
            with tempfile.TemporaryDirectory() as d:
                d = Path(d)
                # the kdb+ entitlement table, as exported: by user, and by desk for desk_b
                (d / "allowed.csv").write_text(f"user,sym\n{P}alice,AAPL\n{P}desk_b,IBM\n{P}desk_b,MSFT\n"
                                               f"{APP},TSLA\n")
                spec = d / "permissions.json"
                spec.write_text(json.dumps({
                    "users": USERS, "service_accounts": [APP], "groups": GROUPS,
                    "endpoints": {P + "desk_a": ["HTTP"], P + "desk_b": ["HTTP", "PGWIRE"], APP: ["HTTP"]},
                    "grants": [{"to": P + "desk_b", "select": [Q]}],
                    "rows": {"tables": {T: "sym"}, "to": [P + "desk_a", P + "desk_b", APP],
                             "entitlements": {"file": "allowed.csv", "principal": "user", "value": "sym"}},
                    "unmapped": [{"rule": "no queries before 07:00", "reason": "no time-of-day rule"}]}))
                code, out = run("plan", spec, "--out", str(d / "permissions.sql"))
                assert code == 0, out
                for step in ("apply", "entitlements", "verify"):
                    code, out = run(step, spec)
                    print(f"--- {step}\n{out.strip()}")
                    assert code == 0, f"{step} failed"
                code, out = run("apply", spec)
                assert code != 0 and "already exist" in out, "a second apply must refuse without --replace"
                code, out = run("apply", spec, "--replace")
                assert code == 0, out

                db.execute(f"GRANT SELECT ON {T} TO {P}desk_a")  # fault 1: the filter can be bypassed
                code, out = run("verify", spec)
                assert code != 0 and "bypassed" in out, out
                db.execute(f"REVOKE SELECT ON {T} FROM {P}desk_a")
                db.execute(f"CREATE OR REPLACE VIEW rls_{T} AS (SELECT * FROM {T})")  # fault 2: no filter
                code, out = run("verify", spec)
                assert code != 0 and "entitlements allow" in out, out
                print("--- faults reported:", [l for l in out.splitlines() if l.startswith("PROBLEM")][:3])
        finally:
            cleanup(db)
    print("permissions: applied and verified on QuestDB Enterprise; both faults reported")


if __name__ == "__main__":
    main()
