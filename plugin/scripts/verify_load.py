#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12"
# dependencies = ["questdb==6.1.0", "pyarrow==26.0.1", "numpy==2.5.5"]
# ///
"""Verify loaded tables against the export files, column by column.

For every column the export side is converted exactly as load.py converts it
(time of day + partition date, q epochs, unsigned bytes, ...) and reduced to
statistics in QuestDB's own units; the same statistics are computed in
QuestDB with one query per table:

  numeric        non-null count, sum, min, max
  temporal       non-null count, min, max (ns, us or ms as stored)
  BOOLEAN        count of true
  SYMBOL         non-null count, distinct count
  VARCHAR        non-null count, total length
  UUID           non-null count
  DOUBLE[]       non-null count, total length, non-null elements, element sum
  BINARY         row count only

QuestDB nulls that differ from the export by design are expected, not
flagged: NaN becomes null; BOOLEAN, BYTE and SHORT have no null (0/false).
QuestDB's statistics are read over QWP, so an infinite double (q 0w) is
compared as infinity: REST JSON would print it as null.

Usage: uv run verify_load.py --manifest manifest.json [--host localhost:9000]
          [--tables a,b] [--json OUT]
"""
import argparse
import calendar
import datetime as dt
import json
import math
import struct
import sys
from pathlib import Path

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parent))
from kdbmig import journal  # noqa: E402
from kdbmig.qdb import ident  # noqa: E402
from kdbmig.qwp import connect, query_row  # noqa: E402
from kdbmig.qtypes import Q_EPOCH_NS  # noqa: E402

NUMERIC = ("BYTE", "SHORT", "INT", "LONG", "FLOAT", "DOUBLE")
TEMPORAL = {"TIMESTAMP_NS": 1, "TIMESTAMP": 1_000, "DATE": 1_000_000}  # ns per unit
NOT_NULLABLE = ("BOOLEAN", "BYTE", "SHORT")
DAY_NS = 86_400 * 10**9
P = 2_147_483_647  # checksum modulus: keeps sum(x / P) and sum(x % P) inside a LONG


def kind(target: str) -> str:
    if target in NUMERIC or target.startswith("DECIMAL"):
        return "num"
    if target in TEMPORAL:
        return "time"
    if target in ("BOOLEAN", "SYMBOL", "VARCHAR", "UUID"):
        return target.lower()
    if target.endswith("[]"):
        return "array"
    return "other"


def to_int64(arr):
    t = arr.type
    if pa.types.is_time32(t) or pa.types.is_date32(t):
        return arr.cast(pa.int32()).cast(pa.int64())
    if pa.types.is_temporal(t):
        return arr.cast(pa.int64())
    return arr.cast(pa.int64())


def months_to_ms(arr):
    out = []
    for m in arr.to_pylist():
        if m is None:
            out.append(None)
            continue
        y, mo = divmod(m, 12)
        d = dt.date(2000 + y, mo + 1, 1)
        out.append(calendar.timegm(d.timetuple()) * 1000)
    return pa.array(out, pa.int64())


def convert(arr, col, date):
    """Export column -> values as QuestDB stores them (ints in the target's
    unit for temporals, numbers for numerics, text otherwise)."""
    if pa.types.is_dictionary(arr.type):
        arr = arr.cast(arr.type.value_type)
    conv, target, mult = col["conv"], col["target"], col.get("mult", 1)
    k = kind(target)
    if k == "time":
        unit = TEMPORAL[target]
        if conv == "date_plus":
            d = (dt.date.fromisoformat(date) - dt.date(1970, 1, 1)).days * DAY_NS
            ns = pc.add(pc.multiply(to_int64(arr), mult), d)
        elif conv == "q_epoch_ns":
            ns = pc.add(to_int64(arr), Q_EPOCH_NS)
        elif conv == "q_epoch_days":
            ns = pc.multiply(pc.add(to_int64(arr), 10957), DAY_NS)
        elif conv == "q_epoch_months":
            return months_to_ms(arr) if unit == 1_000_000 else pc.multiply(months_to_ms(arr), 1_000_000 // unit)
        elif conv == "q_datetime":
            # QuestDB round() is half up; match it
            r = pc.round(pc.multiply(arr, 86_400_000_000.0), round_mode="half_up")
            us = pc.add(pc.cast(r, pa.int64()), Q_EPOCH_NS // 1000)
            ns = pc.multiply(us, 1000)
        elif pa.types.is_timestamp(arr.type):
            ns = pc.multiply(to_int64(arr), {"s": 10**9, "ms": 10**6, "us": 10**3, "ns": 1}[arr.type.unit])
        elif pa.types.is_date32(arr.type):
            ns = pc.multiply(to_int64(arr), DAY_NS)
        else:
            raise ValueError(f"{col['name']}: no verify rule for {conv} from {arr.type}")
        return pc.divide(ns, unit) if unit != 1 else ns
    if k == "num":
        if conv == "u8_from_i8":
            a = to_int64(arr)
            return pc.if_else(pc.less(a, 0), pc.add(a, 256), a)
        if conv == "scale":
            return pc.multiply(to_int64(arr), mult)
        if pa.types.is_time(arr.type) or pa.types.is_duration(arr.type):
            return to_int64(arr)
        return arr
    return arr


class Acc:
    def __init__(self, col):
        self.col = col
        self.k = kind(col["target"])
        self.nonnull = 0
        self.sum = 0.0
        self.min = None
        self.max = None
        self.true = 0
        self.distinct = set()
        self.length = 0
        self.cq = 0  # exact checksum for integers and temporals: sum(x / P), sum(x % P)
        self.cr = 0
        self.exact = self.k == "time" or col["target"] in ("BYTE", "SHORT", "INT", "LONG")

    def add(self, arr):
        t = self.col["target"]
        if self.k == "num" and pa.types.is_floating(arr.type):
            # NaN loads as NULL; +/-Infinity is stored and aggregated as infinity
            arr = pc.if_else(pc.is_nan(arr), pa.scalar(None, arr.type), arr)
        nn = len(arr) - arr.null_count
        if t in NOT_NULLABLE:
            nn = len(arr)
            if self.k == "num":
                arr = pc.fill_null(arr, 0)
            elif self.k == "boolean":
                arr = pc.fill_null(arr, False)
        self.nonnull += nn
        if self.k in ("num", "time") and nn:
            mm = pc.min_max(arr)
            lo, hi = mm["min"].as_py(), mm["max"].as_py()
            if lo is not None:
                self.min = lo if self.min is None else min(self.min, lo)
                self.max = hi if self.max is None else max(self.max, hi)
            if self.k == "num":
                self.sum += pc.sum(arr.cast(pa.float64())).as_py() or 0.0
            if self.exact:
                x = arr.cast(pa.int64())
                q = pc.divide(x, P)  # Arrow integer division truncates toward zero, like Java
                r = pc.subtract(x, pc.multiply(q, P))
                self.cq += pc.sum(q).as_py() or 0
                self.cr += pc.sum(r).as_py() or 0
        elif self.k == "boolean":
            self.true += pc.sum(arr.cast(pa.int64())).as_py() or 0
        elif self.k == "symbol":
            self.distinct.update(v for v in pc.unique(arr).to_pylist() if v is not None)
        elif self.k == "varchar":
            self.length += pc.sum(pc.utf8_length(arr.cast(pa.string()))).as_py() or 0
        elif self.k == "array":
            self.length += pc.sum(pc.list_value_length(arr)).as_py() or 0
            flat = pc.list_flatten(arr).cast(pa.float64())
            flat = pc.drop_null(pc.if_else(pc.is_nan(flat), pa.scalar(None, pa.float64()), flat))
            self.true += len(flat)  # non-null elements (NaN is null in QuestDB)
            self.sum += pc.sum(flat).as_py() or 0.0

    def result(self):
        r = {"count": self.nonnull}
        if self.k == "num":
            r.update(sum=self.sum, min=self.min, max=self.max)
        elif self.k == "time":
            r.update(min=self.min, max=self.max)
        if self.exact:
            r.update(cq=self.cq, cr=self.cr)
        elif self.k == "boolean":
            r = {"true": self.true}
        elif self.k == "symbol":
            r["distinct"] = len(self.distinct)
        elif self.k == "varchar":
            r["length"] = self.length
        elif self.k == "array":
            r.update(length=self.length, elements=self.true, sum=self.sum)
        elif self.k == "other":
            r = {}
        return r


def qdb_exprs(col):
    c, k = ident(col["name"]), kind(col["target"])
    exact = {"cq": f"sum(CAST({c} AS LONG) / {P})", "cr": f"sum(CAST({c} AS LONG) % {P})"}
    if k == "num":
        e = {"count": f"count({c})", "sum": f"sum(CAST({c} AS DOUBLE))",
             "min": f"min({c})", "max": f"max({c})"}
        return {**e, **exact} if col["target"] in ("BYTE", "SHORT", "INT", "LONG") else e
    if k == "time":
        return {"count": f"count({c})", "min": f"CAST(min({c}) AS LONG)",
                "max": f"CAST(max({c}) AS LONG)", **exact}
    if k == "boolean":
        return {"true": f"sum(CASE WHEN {c} THEN 1 ELSE 0 END)"}
    if k == "symbol":
        return {"count": f"count({c})", "distinct": f"count_distinct({c})"}
    if k == "varchar":
        return {"count": f"count({c})", "length": f"sum(length({c}))"}
    if k == "uuid":
        return {"count": f"count({c})"}
    if k == "array":
        # CASE cannot switch on an array; dim_length is null for a null array
        return {"count": f"count() - sum(CASE WHEN dim_length({c}, 1) IS NULL THEN 1 ELSE 0 END)",
                "length": f"sum(dim_length({c}, 1))", "elements": f"sum(array_count({c}))",
                "sum": f"sum(array_sum({c}))"}
    return {}


def f32(x: float) -> float:
    return struct.unpack("f", struct.pack("f", x))[0]


def close(a, b) -> bool:
    # QuestDB has no NaN: a sum of +inf and -inf, NaN on the export side, is null
    if isinstance(a, float) and math.isnan(a) and b is None:
        return True
    if a is None or b is None:
        return a == b or (a in (None, 0) and b in (None, 0))
    if isinstance(a, float) or isinstance(b, float):
        if math.isnan(a) and math.isnan(b):
            return True
        if math.isinf(a) or math.isinf(b):
            return a == b
        # float sums differ only by summation order: about n * 1e-16 relative
        return abs(a - b) <= 1e-11 * max(1.0, abs(a), abs(b))
    return a == b


def verify_table(db, root, name, t, dates=None):
    """dates: only these days (ISO), on both sides: the export's files for those
    dates and QuestDB's rows in them, as after a refill of one day."""
    cols = [c for c in t["columns"] if not c.get("synthetic")]  # as_of is not in the export
    accs = [Acc(c) for c in cols]
    rows = 0
    where = ""
    files = t["files"]
    if dates:
        if not t.get("designated") or t["designated"] == "none":
            raise SystemExit(f"--dates: {name} has no designated timestamp")
        files = [f for f in files if f.get("date") in dates]
        where = f" WHERE {ident(t['designated'])} IN '[{', '.join(sorted(dates))}]'"
    for f in files:
        tbl = pq.read_table(root / (f.get("staged") or f["path"]),
                            columns=[c["name"] for c in cols])
        rows += tbl.num_rows
        for acc in accs:
            if acc.k == "other":
                continue
            acc.add(convert(tbl.column(acc.col["name"]), acc.col, f.get("date")))
    exprs, keys = ["count()"], [("_rows", None)]
    for acc in accs:
        for stat, e in qdb_exprs(acc.col).items():
            exprs.append(e)
            keys.append((acc.col["name"], stat))
    got = query_row(db, f"SELECT {', '.join(exprs)} FROM {ident(name)}{where}")
    problems = []
    if got[0] != rows:
        problems.append({"column": "*", "stat": "rows", "export": rows, "questdb": got[0]})
    expect = {acc.col["name"]: acc.result() for acc in accs}
    targets = {c["name"]: c["target"] for c in cols}
    for (cname, stat), v in zip(keys[1:], got[1:]):
        e = expect[cname].get(stat)
        if targets[cname] == "FLOAT" and stat in ("min", "max") and e is not None and v is not None:
            e, v = f32(e), f32(v)  # QuestDB prints FLOAT in its shortest float32 form
        if not close(e, v):
            problems.append({"column": cname, "stat": stat, "export": e, "questdb": v})
    return {"table": name, "rows": rows, "columns_checked": sum(1 for a in accs if a.k != "other"),
            "status": "OK" if not problems else "MISMATCH", "problems": problems}


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--manifest", type=Path, required=True)
    p.add_argument("--host", help="host:port or connect string (default $QDB_CLIENT_CONF, else localhost:9000)")
    p.add_argument("--tables")
    p.add_argument("--json", type=Path)
    p.add_argument("--dates", help="only these days, ISO, comma separated (after a refill): "
                                   "the export's files for them against QuestDB's rows in them")
    a = p.parse_args()
    dates = set(a.dates.split(",")) if a.dates else None
    if dates:
        for d in dates:
            dt.date.fromisoformat(d)  # a bad date fails here, not as a TICK error
    m = json.loads(a.manifest.read_text())
    root = Path(m["copy_root"])
    only = set(a.tables.split(",")) if a.tables else None
    results = []
    with connect(a.host) as db:
        for name, t in m["tables"].items():
            if (only and name not in only) or t.get("skip"):
                continue
            r = verify_table(db, root, name, t, dates)
            results.append(r)
            print(json.dumps(r), flush=True)
            journal.record("verify", "verify every column against the export", subject=f"table:{name}",
                           status="verified" if r["status"] == "OK" else f"verify {r['status']}",
                           evidence=r)
    if a.json:
        a.json.write_text(json.dumps(results, indent=1) + "\n")
    bad = [r["table"] for r in results if r["status"] != "OK"]
    print("VERIFY " + ("OK" if not bad else f"MISMATCH in {bad}"))
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
