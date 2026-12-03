#!/usr/bin/env python3
"""Load tables described by manifest.json into QuestDB with server-side SQL.

Per table: CREATE TABLE from the column plans, then one
INSERT INTO t SELECT <conversions> FROM read_parquet('<file>') per file, in
partition date then file order, so rows with equal timestamps keep the
export's order. No rows pass through this script. Row counts are checked
against the manifest.

Usage: python3 load.py --manifest manifest.json [--host localhost:9000]
          [--tables a,b] [--replace] [--index posting|none] [--dry-run]
"""
import argparse
import datetime as dt
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from kdbmig import journal  # noqa: E402
from kdbmig.qdb import QdbError, exec_sql, ident, literal, scalar, wait_wal  # noqa: E402
from kdbmig.qtypes import Q_EPOCH_NS  # noqa: E402

Q_EPOCH_DAYS = 10957  # 2000.01.01 - 1970.01.01


def day_ns(date: str) -> int:
    d = dt.date.fromisoformat(date)
    return (d - dt.date(1970, 1, 1)).days * 86_400 * 10**9


def expr(col: dict, date, load_ts: str = None) -> str:
    src = ident(col["name"])
    conv, target, mult = col["conv"], col["target"], col.get("mult", 1)
    if conv == "load_time":  # added by assess (as_of): not in the export
        return f"CAST({literal(load_ts)} AS {target})"
    # INT * INT is 32-bit in QuestDB and overflows: widen before scaling
    scaled = src if mult == 1 else f"CAST({src} AS LONG) * {mult}"
    if conv == "copy":
        return src
    if conv == "cast":
        return f"CAST({src} AS {target})"
    if conv == "date_plus":
        if date is None:
            raise ValueError(f"{col['name']}: time of day needs a partition date")
        return f"CAST({day_ns(date)} + {scaled} AS TIMESTAMP_NS)"
    if conv == "scale":
        return f"CAST({scaled} AS {target})"
    if conv == "q_epoch_ns":
        return f"CAST({src} + {Q_EPOCH_NS} AS TIMESTAMP_NS)"
    if conv == "q_epoch_days":
        return f"CAST((CAST({src} AS LONG) + {Q_EPOCH_DAYS}) * 86400000 AS DATE)"
    if conv == "q_epoch_months":
        return f"CAST(dateadd('M', {src}, CAST('2000-01-01' AS DATE)) AS DATE)"
    if conv == "q_datetime":
        return f"CAST(CAST(round({src} * 86400000000.0) AS LONG) + {Q_EPOCH_NS // 1000} AS TIMESTAMP)"
    if conv == "u8_from_i8":
        return f"CAST(CASE WHEN {src} < 0 THEN {src} + 256 ELSE {src} END AS SHORT)"
    if conv == "uuid":
        return f"CAST({src} AS UUID)"
    if conv == "list":
        # read_parquet turns [] into [null]; stage.py wrote the list length
        return f"CASE WHEN {ident(col['name'] + '__len')} = 0 THEN ARRAY[]::double[] ELSE {src} END"
    raise ValueError(f"unknown conv {conv}")


def create_sql(name: str, t: dict, index: str) -> str:
    defs = []
    for c in t["columns"]:
        d = f"{ident(c['name'])} {c['target']}"
        if c.get("index") == "posting" and index == "posting" and c["target"] == "SYMBOL":
            d += " INDEX TYPE POSTING"
        defs.append(d)
    sql = f"CREATE TABLE {ident(name)} (\n  " + ",\n  ".join(defs) + "\n)"
    if t["designated"]:
        sql += f" TIMESTAMP({ident(t['designated'])}) PARTITION BY {t['partition_by']}"
        if t.get("dedup_keys"):
            sql += " DEDUP UPSERT KEYS(" + ", ".join(ident(k) for k in t["dedup_keys"]) + ")"
    return sql


def insert_sql(name: str, t: dict, f: dict, load_ts: str) -> str:
    path = f.get("staged") or f["path"]
    cols = ", ".join(ident(c["name"]) for c in t["columns"])
    exprs = ", ".join(expr(c, f.get("date"), load_ts) for c in t["columns"])
    return f"INSERT INTO {ident(name)} ({cols}) SELECT {exprs} FROM read_parquet({literal(path)})"


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--manifest", type=Path, required=True)
    p.add_argument("--host", help="host:port or connect string (default $QDB_CLIENT_CONF, else localhost:9000)")
    p.add_argument("--tables")
    p.add_argument("--replace", action="store_true", help="drop existing tables first")
    p.add_argument("--append", action="store_true",
                   help="insert into existing tables (a refill of days already dropped there); "
                        "checks the rows added instead of the table's total")
    p.add_argument("--index", choices=["posting", "none"], default="posting")
    p.add_argument("--dry-run", action="store_true", help="print the SQL only")
    a = p.parse_args()
    if a.append and a.replace:
        sys.exit("--append and --replace cannot be combined")
    m = json.loads(a.manifest.read_text())
    only = set(a.tables.split(",")) if a.tables else None
    bad = 0
    for name, t in m["tables"].items():
        if (only and name not in only) or t.get("skip"):
            continue
        ddl = create_sql(name, t, a.index)
        # one value for every row of this load: the as_of of tables without a time column
        load_ts = dt.datetime.now(dt.timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")
        inserts = [insert_sql(name, t, f, load_ts) for f in t["files"]]
        if a.dry_run:
            print(ddl + ";")
            for s in inserts:
                print(s + ";")
            continue
        try:
            before = 0
            if a.append:
                before = scalar(a.host, f"SELECT count() FROM {ident(name)}")
            else:
                if a.replace:
                    exec_sql(a.host, f"DROP TABLE IF EXISTS {ident(name)}")
                exec_sql(a.host, ddl)
            t0 = time.perf_counter()
            for s in inserts:
                exec_sql(a.host, s)
            if t["designated"]:
                wait_wal(a.host, name)
            n = scalar(a.host, f"SELECT count() FROM {ident(name)}") - before
        except QdbError as e:
            print(f"{name}: ERROR {e}", flush=True)
            journal.record("load", "load table", subject=f"table:{name}", output=ddl,
                           status="error", evidence=str(e))
            bad += 1
            continue
        secs = time.perf_counter() - t0
        ok = n == t["rows"]
        bad += not ok
        print(f"{name}: {n:,} rows {'added ' if a.append else ''}(export {t['rows']:,}) "
              f"{'OK' if ok else 'MISMATCH'}, {len(inserts)} file(s), {secs:.1f}s", flush=True)
        journal.record("load", "append to table" if a.append else "load table", subject=f"table:{name}",
                       input={"files": len(inserts), "export_rows": t["rows"]},
                       output=(inserts[0] if a.append and inserts else
                               ddl + (";\n-- then, per file:\n" + inserts[0] if inserts else "")),
                       note=("existing table dropped first (--replace)" if a.replace else
                             "appended to the existing table (a refill)" if a.append else None),
                       status="loaded" if ok else "row count mismatch", evidence={"rows": n})
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
