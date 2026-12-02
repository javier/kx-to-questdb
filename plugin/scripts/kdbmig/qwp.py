"""Read query results over QWP (needs the questdb, pyarrow and numpy packages).

REST JSON and /exp CSV print an infinite double as null or an empty cell, so a
q `0w` could not be told from a null. QWP returns the doubles themselves.
fetch_csv writes a result in /exp's CSV layout (ISO timestamps with a Z,
true/false, Java-style doubles, arrays as [1.0,2.0], empty cells for nulls)
except that infinities are written as Infinity and -Infinity.
"""
import csv
import datetime as dt
import ipaddress
import math
import time
from pathlib import Path

import numpy as np
import pyarrow as pa
import questdb

from .qdb import target

EPOCH = dt.datetime(1970, 1, 1)
UNIT_DIGITS = {"s": 0, "ms": 3, "us": 6, "ns": 9}


def connect(host=None):
    """Open a QWP connection from --host / QDB_CLIENT_CONF (see kdbmig.qdb).
    A failure to connect ends the script with a readable message."""
    t = target(host)
    try:
        return questdb.connect(t.conf)
    except questdb.QuestDBError as e:
        msg = f"cannot connect to QuestDB over QWP ({t.shown}): {e}"
        if "certificate" in str(e).lower():
            msg += ("\n  private CA: add tls_roots=/path/ca.pem (the CA that signed the"
                    " server certificate); self-signed demo instance only: tls_verify=unsafe_off")
        raise SystemExit(msg) from None


def jfloat(x, f32: bool = False) -> str:
    """Format a double the way QuestDB prints it (Java style: 1.5, 1.0E-7,
    1.234567890125E11); FLOAT columns in their shortest float32 form."""
    if x is None or math.isnan(x):
        return ""
    if math.isinf(x):
        return "Infinity" if x > 0 else "-Infinity"
    v = np.float32(x) if f32 else np.float64(x)
    a = abs(float(v))
    if a == 0:
        return "-0.0" if math.copysign(1.0, x) < 0 else "0.0"
    if 1e-3 <= a < 1e7:
        return np.format_float_positional(v, unique=True, trim="0")
    m, e = np.format_float_scientific(v, unique=True, trim="0").split("e")
    return f"{m}E{int(e)}"


def iso(v, digits: int) -> str:
    if v is None:
        return ""
    secs, frac = divmod(v, 10 ** digits)
    t = EPOCH + dt.timedelta(seconds=secs)
    return t.strftime("%Y-%m-%dT%H:%M:%S") + (f".{frac:0{digits}d}" if digits else "") + "Z"


def array_text(v) -> str:
    if v is None:
        return "null"
    if isinstance(v, list):
        return "[" + ",".join(array_text(x) for x in v) + "]"
    return jfloat(v) or "null"


def formatter(arr_type, qtype: str):
    """Return (prepare, fmt): prepare maps an Arrow column to one whose
    to_pylist() fmt turns into CSV text."""
    if pa.types.is_timestamp(arr_type):
        d = UNIT_DIGITS[arr_type.unit]
        return (lambda c: c.cast(pa.int64())), (lambda v: iso(v, d))
    if pa.types.is_boolean(arr_type):
        return None, lambda v: "" if v is None else ("true" if v else "false")
    if pa.types.is_float32(arr_type):
        return None, lambda v: jfloat(v, f32=True)
    if pa.types.is_floating(arr_type):
        return None, jfloat
    if qtype == "char":
        return None, lambda v: "" if not v else chr(v)
    if qtype == "ipv4":
        return None, lambda v: "" if not v else str(ipaddress.IPv4Address(v))
    if pa.types.is_list(arr_type) or pa.types.is_large_list(arr_type):
        return None, array_text
    if pa.types.is_binary(arr_type) or pa.types.is_large_binary(arr_type):
        return None, lambda v: "" if v is None else v.hex()
    return None, lambda v: "" if v is None else str(v)


def fetch_csv(db, query: str, out: Path) -> float:
    """Run a query over QWP and write the result as CSV. Returns seconds."""
    t0 = time.perf_counter()
    table_csv(db.query(query).to_arrow(), out)
    return time.perf_counter() - t0


def table_csv(table, out: Path) -> None:
    """Write an Arrow table in the harness's CSV layout (see module doc)."""
    fmts = []
    for f in table.schema:
        meta = f.metadata or {}
        fmts.append(formatter(f.type, meta.get(b"questdb.column_type", b"").decode()))
    with open(out, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(table.column_names)
        for batch in table.to_batches(max_chunksize=65536):
            cols = []
            for col, (prep, fmt) in zip(batch.columns, fmts):
                cols.append([fmt(v) for v in (prep(col) if prep else col).to_pylist()])
            w.writerows(zip(*cols))


def query_row(db, query: str) -> list:
    """First row of a result as Python values (None for null)."""
    table = db.query(query).to_arrow()
    if table.num_rows == 0:
        return []
    return [c[0].as_py() for c in table.columns]
