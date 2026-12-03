#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12"
# dependencies = ["questdb==6.1.0", "pyarrow==26.0.1", "numpy==2.5.5"]
# ///
"""Map kdb+ access control to QuestDB Enterprise, from a reviewed spec.

  plan          permissions.json -> permissions.sql, in the order to run it
  apply         run permissions.sql (refuses if a name the mapping creates is
                already taken, unless --replace)
  entitlements  (re)load the row entitlements: empties rls_entitlements and
                fills it from the kdb+ entitlement export; rerun it whenever
                they change in the source
  verify        check every grant with SHOW PERMISSIONS, then the row filters
                as each entitled user: a temporary service account gets that
                user's entitlements and grants, logs in through ASSUME, and
                must see exactly the rows the entitlements allow and no base
                table; the entitlements are reloaded afterwards

The spec (permissions.json), written by the agent from the kdb+ handlers and
reviewed with the user:
  {"users": ["alice", "bob"],
   "service_accounts": ["risk_app"],
   "groups": {"desk_a": ["alice"], "desk_b": ["bob"]},
   "endpoints": {"desk_a": ["HTTP"], "desk_b": ["HTTP", "PGWIRE"], "risk_app": ["HTTP"]},
   "grants": [{"to": "desk_b", "select": ["quote", "trade(sym, price)"]}],
   "rows": {"tables": {"trade": "sym"},
            "to": ["desk_a", "desk_b"],
            "entitlements": {"file": "export/perm_allowed", "principal": "user", "value": "sym",
                             "table": null}},
   "unmapped": [{"rule": "no queries before 07:00", "reason": "no time-of-day rule in QuestDB"}]}

Row filters follow QuestDB's row-level security recipe with one view per
table: rls_<table> keeps the rows whose filter column is in the caller's
entitlements, read through rls_my_entitlements (the caller's own rows of
rls_entitlements, by current_user()). A principal in rows.to reads
rls_<table>, never the table. A filter column must be SYMBOL. Entitlement
rows may name a user, a service account or a group (expanded to its members).
Users are created without a password: set passwords, or external
authentication, as the administrator decides.
"""
import argparse
import json
import re
import sys
from pathlib import Path

import pyarrow as pa
import pyarrow.csv as pacsv
import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parent))
from kdbmig import journal  # noqa: E402

NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
SELECT_ON = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)(?:\(\s*([A-Za-z_][A-Za-z0-9_]*(?:\s*,\s*[A-Za-z_][A-Za-z0-9_]*)*)\s*\))?")
ENDPOINTS = {"HTTP", "PGWIRE", "ILP"}
ENT, MINE, CHECK = "rls_entitlements", "rls_my_entitlements", "kdbmig_rlscheck"


class SpecError(ValueError):
    pass


def load_spec(path: Path) -> dict:
    spec = json.loads(path.read_text())
    users, sas = spec.get("users", []), spec.get("service_accounts", [])
    groups = spec.get("groups", {})
    principals = set(users) | set(sas) | set(groups)
    for n in principals:
        if not NAME.fullmatch(n):
            raise SpecError(f"name {n!r}: use letters, digits and _")
    for g, members in groups.items():
        for m in members:
            if m not in users:
                raise SpecError(f"group {g}: member {m!r} is not in users (only users join groups)")
    for p, eps in spec.get("endpoints", {}).items():
        if p not in principals:
            raise SpecError(f"endpoints: unknown principal {p!r}")
        if set(eps) - ENDPOINTS:
            raise SpecError(f"endpoints of {p}: {sorted(set(eps) - ENDPOINTS)} not in {sorted(ENDPOINTS)}")
    for gr in spec.get("grants", []):
        if gr.get("to") not in principals:
            raise SpecError(f"grants: unknown principal {gr.get('to')!r}")
        for s in gr.get("select", []):
            if not SELECT_ON.fullmatch(s.strip()):
                raise SpecError(f"grants: {s!r} is not table or table(col, ...)")
    rows = spec.get("rows")
    if rows:
        for t, col in rows.get("tables", {}).items():
            if not (NAME.fullmatch(t) and NAME.fullmatch(col)):
                raise SpecError(f"rows.tables: {t}.{col}")
        for p in rows.get("to", []):
            if p not in principals:
                raise SpecError(f"rows.to: unknown principal {p!r}")
        e = rows.get("entitlements") or {}
        for k in ("file", "principal", "value"):
            if not e.get(k):
                raise SpecError(f"rows.entitlements.{k} is required")
    spec.setdefault("users", []), spec.setdefault("service_accounts", []), spec.setdefault("groups", {})
    return spec


def plan(spec: dict) -> list:
    """Statements in the order to run them: principals, memberships, endpoint
    and table grants, then the row filter objects and their grants."""
    s = [f"CREATE USER IF NOT EXISTS {u} WITH NO PASSWORD" for u in spec["users"]]
    s += [f"CREATE SERVICE ACCOUNT IF NOT EXISTS {a}" for a in spec["service_accounts"]]
    s += [f"CREATE GROUP IF NOT EXISTS {g}" for g in spec["groups"]]
    s += [f"ADD USER {m} TO {g}" for g, ms in spec["groups"].items() for m in ms]
    s += [f"GRANT {', '.join(sorted(eps))} TO {p}" for p, eps in spec.get("endpoints", {}).items() if eps]
    for gr in spec.get("grants", []):
        for on in gr.get("select", []):
            s.append(f"GRANT SELECT ON {on.strip()} TO {gr['to']}")
    rows = spec.get("rows")
    if rows and rows.get("tables"):
        s.append(f"CREATE TABLE IF NOT EXISTS {ENT} (principal SYMBOL, table_name SYMBOL, value SYMBOL)")
        s.append(f"CREATE OR REPLACE VIEW {MINE} AS (SELECT table_name, value FROM {ENT} "
                 f"WHERE principal = current_user())")
        for t, col in rows["tables"].items():
            s.append(f"CREATE OR REPLACE VIEW rls_{t} AS (SELECT * FROM {t} WHERE {col} IN "
                     f"(SELECT value FROM {MINE} WHERE table_name = '{t}'))")
        for p in rows.get("to", []):
            s.append(f"GRANT SELECT ON {MINE} TO {p}")
            s += [f"GRANT SELECT ON rls_{t} TO {p}" for t in rows["tables"]]
    return s


def created_names(spec) -> list:
    rows = spec.get("rows") or {}
    return [ENT, MINE] + [f"rls_{t}" for t in rows.get("tables", {})] if rows.get("tables") else []


# ------------------------------------------------------------------ QuestDB

def db_connect(host):
    from kdbmig.qwp import connect
    return connect(host)


def rows_of(db, sql, binds=None):
    return db.query(sql, binds).to_arrow().to_pylist() if binds else db.query(sql).to_arrow().to_pylist()


def existing(db) -> set:
    names = {r["table_name"] for r in rows_of(db, "SELECT table_name FROM tables()")}
    names |= {r["view_name"] for r in rows_of(db, "SELECT view_name FROM views()")}
    return names


def apply(a):
    spec = load_spec(a.spec)
    stmts = plan(spec)
    with db_connect(a.host) as db:
        have = existing(db)
        taken = [n for n in created_names(spec) if n in have]
        if taken and not a.replace:
            sys.exit(f"apply: {taken} already exist. If a previous apply made them, rerun with --replace; "
                     f"otherwise rename the customer's objects first")
        for t, col in (spec.get("rows") or {}).get("tables", {}).items():
            if t not in have:
                sys.exit(f"apply: table {t} is not loaded")
            types = {r["column"]: r["type"] for r in rows_of(db, f"SELECT \"column\", type FROM table_columns('{t}')")}
            if types.get(col) != "SYMBOL":
                sys.exit(f"apply: row filter column {t}.{col} is {types.get(col)}; it must be SYMBOL "
                         f"(IN with a subquery needs SYMBOL)")
        for s in stmts:
            db.execute(s)
            print("ok", s)
    journal.record("permissions", "apply the access control mapping", subject="permission:mapping",
                   input=journal.file_ref(a.spec), output="\n".join(s + ";" for s in stmts),
                   note=(f"{len(spec.get('unmapped', []))} kdb+ rule(s) with no QuestDB equivalent: "
                         + "; ".join(u.get("rule", "") for u in spec.get("unmapped", [])))
                   if spec.get("unmapped") else None, status="applied")
    print(f"apply: {len(stmts)} statements")


def read_entitlements(spec, base: Path) -> list:
    """(principal, table, value) rows from the kdb+ entitlement export, groups
    expanded to their members, limited to the filtered tables."""
    e = spec["rows"]["entitlements"]
    src = (base / e["file"]) if not Path(e["file"]).is_absolute() else Path(e["file"])
    files = sorted(src.rglob("*.parquet")) + sorted(src.rglob("*.csv")) if src.is_dir() else [src]
    tables = []
    for f in files:
        tables.append(pq.read_table(f) if f.suffix == ".parquet" else pacsv.read_csv(f))
    t = pa.concat_tables(tables, promote_options="default") if len(tables) > 1 else tables[0]
    filtered = list(spec["rows"]["tables"])
    principals = t.column(e["principal"]).cast(pa.string()).to_pylist()
    values = t.column(e["value"]).cast(pa.string()).to_pylist()
    tnames = t.column(e["table"]).cast(pa.string()).to_pylist() if e.get("table") else [None] * len(values)
    known = set(spec["users"]) | set(spec["service_accounts"])
    out, unknown = set(), set()
    for p, v, tn in zip(principals, values, tnames):
        if p is None or v is None:
            continue
        who = spec["groups"].get(p) or ([p] if p in known else [])
        if not who:
            unknown.add(p)
        for w in who:
            for tab in ([tn] if tn else filtered):
                if tab in filtered:
                    out.add((w, tab, v))
    return sorted(out), sorted(unknown)


def load_entitlements(db, rows):
    db.execute(f"TRUNCATE TABLE {ENT}")
    for i in range(0, len(rows), 500):
        vals = ", ".join("(" + ", ".join("'" + x.replace("'", "''") + "'" for x in r) + ")" for r in rows[i:i + 500])
        db.execute(f"INSERT INTO {ENT} VALUES {vals}")


def entitlements(a):
    spec = load_spec(a.spec)
    rows, unknown = read_entitlements(spec, a.spec.parent)
    with db_connect(a.host) as db:
        load_entitlements(db, rows)
        n = rows_of(db, f"SELECT count() n FROM {ENT}")[0]["n"]
    per = {}
    for p, t, _ in rows:
        per.setdefault(t, set()).add(p)
    print(f"entitlements: {n} rows for {sum(len(v) for v in per.values())} principal-table pairs")
    if unknown:
        print(f"  not in the spec, skipped: {unknown}")
    journal.record("permissions", "load row entitlements", subject="permission:entitlements",
                   input=spec["rows"]["entitlements"], output={"rows": n, "principals_per_table":
                                                               {t: len(v) for t, v in per.items()}},
                   note=f"principals not in the spec, skipped: {unknown}" if unknown else None,
                   status="loaded" if n == len(rows) else f"loaded {n} of {len(rows)}")
    if n != len(rows):
        sys.exit(1)


def expected_grants(spec) -> dict:
    """principal -> set of (permission, table, column) the spec gives it directly."""
    exp = {p: set() for p in spec["users"] + spec["service_accounts"] + list(spec["groups"])}
    for p, eps in spec.get("endpoints", {}).items():
        exp[p] |= {(e, None, None) for e in eps}
    for gr in spec.get("grants", []):
        for on in gr.get("select", []):
            m = SELECT_ON.fullmatch(on.strip())
            cols = [c.strip() for c in m.group(2).split(",")] if m.group(2) else [None]
            exp[gr["to"]] |= {("SELECT", m.group(1), c) for c in cols}
    rows = spec.get("rows") or {}
    for p in rows.get("to", []):
        exp[p] |= {("SELECT", MINE, None)} | {("SELECT", f"rls_{t}", None) for t in rows.get("tables", {})}
    return exp


def verify(a):
    spec = load_spec(a.spec)
    problems, checked = [], 0
    rows = spec.get("rows") or {}
    with db_connect(a.host) as db:
        # 1. grants as SHOW PERMISSIONS reports them
        for p, want in expected_grants(spec).items():
            have = {(r["permission"], r["table_name"], r["column_name"]) for r in rows_of(db, f"SHOW PERMISSIONS {p}")}
            for perm, tab, col in sorted(want, key=str):
                ok = (perm, tab, col) in have or (col is not None and (perm, tab, None) in have)
                checked += 1
                if not ok:
                    problems.append(f"{p}: missing {perm}" + (f" on {tab}" if tab else "") + (f"({col})" if col else ""))
            for t in rows.get("tables", {}):
                if p in rows.get("to", []) and any(h[0] == "SELECT" and h[1] == t for h in have):
                    problems.append(f"{p}: holds SELECT on {t} itself, so the row filter rls_{t} can be bypassed")
        # 2. row filters, as each entitled user
        if rows.get("tables"):
            ents, _ = read_entitlements(spec, a.spec.parent)
            mine = {}
            for p, t, v in ents:
                mine.setdefault(p, {}).setdefault(t, set()).add(v)
            counts = {t: {r["v"]: r["n"] for r in rows_of(db, f"SELECT {col}::varchar v, count() n FROM {t}")}
                      for t, col in rows["tables"].items()}
            users = sorted(mine)[: a.users] if a.users else sorted(mine)
            try:
                db.execute(f"CREATE SERVICE ACCOUNT {CHECK}")
                db.execute(f"GRANT HTTP TO {CHECK}")
                db.execute(f"GRANT SELECT ON {MINE} TO {CHECK}")
                for t in rows["tables"]:
                    db.execute(f"GRANT SELECT ON rls_{t} TO {CHECK}")
                for u in users:
                    load_entitlements(db, [(CHECK, t, v) for t, vs in mine[u].items() for v in vs] +
                                      [r for r in ents])
                    db.execute(f"ASSUME SERVICE ACCOUNT {CHECK}")
                    try:
                        for t in rows["tables"]:
                            want = sum(counts[t].get(v, 0) for v in mine[u].get(t, ()))
                            got = rows_of(db, f"SELECT count() n FROM rls_{t}")[0]["n"]
                            checked += 1
                            if got != want:
                                problems.append(f"{u}: rls_{t} shows {got} rows, entitlements allow {want}")
                            try:
                                rows_of(db, f"SELECT count() FROM {t}")
                                problems.append(f"{u}: the base table {t} is readable")
                            except Exception:  # noqa: BLE001 - refused, as it must be
                                checked += 1
                    finally:
                        db.execute(f"EXIT SERVICE ACCOUNT {CHECK}")
                    print(f"row filters as {u}: checked")
            finally:
                try:
                    db.execute(f"DROP SERVICE ACCOUNT {CHECK}")
                except Exception:  # noqa: BLE001 - it may not have been created
                    pass
                load_entitlements(db, ents)  # back to the source's entitlements only
    for p in problems:
        print("PROBLEM", p)
    status = "verified" if not problems else f"{len(problems)} problem(s)"
    journal.record("permissions", "verify grants and row filters", subject="permission:mapping",
                   evidence={"checks": checked, "problems": problems or None}, status=status)
    print(f"verify: {checked} checks, {len(problems)} problems")
    sys.exit(1 if problems else 0)


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("plan")
    s.add_argument("--spec", type=Path, required=True)
    s.add_argument("--out", type=Path, required=True)
    s.add_argument("--host", help=argparse.SUPPRESS)  # plan needs no database; kdbmig passes --host to all
    for name in ("apply", "entitlements", "verify"):
        s = sub.add_parser(name)
        s.add_argument("--spec", type=Path, required=True)
        s.add_argument("--host", help="host:port or connect string (default $QDB_CLIENT_CONF, else localhost:9000)")
        if name == "apply":
            s.add_argument("--replace", action="store_true", help="the mapping's objects exist from a previous apply")
        if name == "verify":
            s.add_argument("--users", type=int, help="check row filters for the first N entitled users only")
    a = p.parse_args()
    try:
        if a.cmd == "plan":
            spec = load_spec(a.spec)
            stmts = plan(spec)
            head = ["-- kdb+ access control mapped to QuestDB Enterprise, generated by kdbmig permissions.py",
                    f"-- from {a.spec}; run in this order"]
            if spec.get("unmapped"):
                head.append("-- kdb+ rules with no QuestDB equivalent (handle them outside the database):")
                head += [f"--   {u.get('rule')}: {u.get('reason')}" for u in spec["unmapped"]]
            a.out.write_text("\n".join(head) + "\n\n" + "\n".join(s + ";" for s in stmts) + "\n")
            print(f"{a.out}: {len(stmts)} statements")
            journal.record("permissions", "plan the access control mapping", subject="permission:mapping",
                           input=journal.file_ref(a.spec), output=journal.file_ref(a.out),
                           note=f"{len(spec.get('unmapped', []))} unmapped rule(s)" if spec.get("unmapped") else None,
                           status="planned")
        else:
            {"apply": apply, "entitlements": entitlements, "verify": verify}[a.cmd](a)
    except SpecError as e:
        sys.exit(f"permissions.json: {e}")


if __name__ == "__main__":
    main()
