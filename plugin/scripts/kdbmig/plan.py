"""Column planning: from a Parquet (Arrow) column, optional q `meta` type and
statistics, decide the QuestDB type, the load expression and whether the
file needs restaging first. Needs pyarrow.

Facts about QuestDB 10.2 read_parquet this relies on (probed 2026-12-02):
  bool, int8, int16 nulls read as false/0       -> restage to a nullable type
  uint8 -> INT; fixed_size_binary(16) unsupported -> restage guid as string
  timestamp[ns|us|ms] -> TIMESTAMP_NS|TIMESTAMP|DATE; date32 -> DATE
  time64 / duration -> LONG; time32 -> INT (raw units)
  string, large_string, dictionary<string> -> VARCHAR
  list<double> -> ARRAY, but an empty list reads as [null]; list<int64> reads
  WRONG values -> restage every list as list<double> plus its length
  decimal128 -> DECIMAL
"""
import pyarrow as pa

from .qtypes import NUMERIC_LISTS, TIME_OF_DAY

UNIT_NS = {"s": 10**9, "ms": 10**6, "us": 10**3, "ns": 1}


def q_from_arrow(t: pa.DataType) -> str:
    if pa.types.is_dictionary(t):
        return "s" if pa.types.is_string(t.value_type) or pa.types.is_large_string(t.value_type) else " "
    if pa.types.is_boolean(t):
        return "b"
    if pa.types.is_int8(t) or pa.types.is_uint8(t):
        return "x"
    if pa.types.is_int16(t) or pa.types.is_uint16(t):
        return "h"
    if pa.types.is_int32(t):
        return "i"
    if pa.types.is_integer(t):
        return "j"
    if pa.types.is_float32(t):
        return "e"
    if pa.types.is_floating(t) or pa.types.is_decimal(t):
        return "f"
    if pa.types.is_string(t) or pa.types.is_large_string(t):
        return "s"  # refined by cardinality
    if pa.types.is_fixed_size_binary(t) and t.byte_width == 16:
        return "g"
    if pa.types.is_binary(t) or pa.types.is_large_binary(t):
        return "X"
    if pa.types.is_timestamp(t):
        return "p"
    if pa.types.is_date(t):
        return "d"
    if pa.types.is_time(t) or pa.types.is_duration(t):
        return "n"
    if pa.types.is_list(t) or pa.types.is_large_list(t):
        v = t.value_type
        if pa.types.is_floating(v):
            return "F"
        if pa.types.is_integer(v):
            return "J"
    return " "


def arrow_unit_ns(t: pa.DataType):
    if pa.types.is_timestamp(t) or pa.types.is_time(t) or pa.types.is_duration(t):
        return UNIT_NS[t.unit]
    return None


def plan_column(name: str, t: pa.DataType, q: str, attr: str, stats: dict,
                has_date: bool) -> dict:
    """Return the column plan. stats: {nulls, min, max, distinct, rows}.

    conv kinds (see load.py for the SQL):
      copy, cast, date_plus (time of day + file date), scale (to ns),
      q_epoch_ns, q_epoch_days, q_epoch_months, q_datetime, u8_from_i8, uuid
    stage: Arrow transform needed before QuestDB can read the column right.
    """
    col = {"name": name, "q": q, "attr": attr or "", "arrow": str(t)}
    notes = []
    stage = None
    nulls = stats.get("nulls", 0)

    def done(target, conv, **kw):
        col.update(target=target, conv=conv, **kw)
        if stage:
            col["stage"] = stage
        if notes:
            col["notes"] = notes
        return col

    if pa.types.is_dictionary(t):
        t = t.value_type
        col["arrow_value"] = str(t)

    # ---- temporal
    if q in TIME_OF_DAY:
        unit = arrow_unit_ns(t) or TIME_OF_DAY[q]
        lo, hi = stats.get("min"), stats.get("max")
        in_day = lo is not None and hi is not None and lo * unit >= 0 and hi * unit < 86_400 * 10**9
        if has_date and (in_day or lo is None):
            return done("TIMESTAMP_NS", "date_plus", mult=unit)
        if q == "n":
            if lo is not None and not in_day:
                notes.append("values outside one day: kept as LONG nanoseconds (a duration)")
            else:
                notes.append("time of day without a partition date: kept as LONG ns; pass --date to make it a timestamp")
            return done("LONG", "scale" if unit != 1 else "copy", mult=unit)
        notes.append(f"q {q} without a date: kept as INT in its own unit")
        return done("INT", "copy")
    if q == "p":
        if pa.types.is_timestamp(t):
            return done("TIMESTAMP_NS", "copy" if t.unit == "ns" else "cast")
        if pa.types.is_integer(t):
            notes.append("raw q timestamp (ns since 2000.01.01)")
            return done("TIMESTAMP_NS", "q_epoch_ns")
    if q == "d" or q == "m":
        if pa.types.is_date(t):
            return done("DATE", "copy" if pa.types.is_date32(t) else "cast")
        if pa.types.is_timestamp(t):
            return done("DATE", "cast")
        if pa.types.is_integer(t):
            notes.append(f"raw q {'date' if q == 'd' else 'month'} (since 2000.01.01)")
            return done("DATE", "q_epoch_days" if q == "d" else "q_epoch_months")
    if q == "z":
        if pa.types.is_floating(t):
            notes.append("raw q datetime (days since 2000.01.01, float)")
            return done("TIMESTAMP", "q_datetime")
        if pa.types.is_timestamp(t):
            return done("TIMESTAMP", "cast")

    # ---- small types where QuestDB cannot hold a null
    if q == "b":
        if nulls:
            notes.append(f"{nulls} nulls read as false (QuestDB BOOLEAN is not nullable; q booleans have no null)")
        if pa.types.is_boolean(t):
            return done("BOOLEAN", "copy")
    if q in ("x", "h"):
        if nulls:
            stage = "int32"
            notes.append(f"{nulls} nulls: SHORT is not nullable, loaded as INT")
            return done("INT", "copy")
        if pa.types.is_int8(t) and q == "x":
            notes.append("q byte is unsigned; signed int8 values mapped back to 0-255")
            return done("SHORT", "u8_from_i8")
        if pa.types.is_int8(t) or pa.types.is_uint8(t) or pa.types.is_uint16(t):
            return done("SHORT", "cast")
        return done("SHORT", "copy")
    if pa.types.is_uint64(t):
        stage = "int64"
        notes.append("uint64 restaged as int64; values above 2^63-1 would overflow")
        return done("LONG", "copy")
    if pa.types.is_uint32(t):
        stage = "int64"
        return done("LONG", "copy")

    if q == "i":
        return done("INT", "copy" if pa.types.is_int32(t) else "cast")
    if q == "j":
        return done("LONG", "copy" if pa.types.is_int64(t) else "cast")
    if q in ("e", "f") and stats.get("inf"):
        notes.append(f"{stats['inf']} infinite values (q 0w/-0w): stored and aggregated as infinity, but "
                     "IS NULL is true for them and output prints them empty; check queries that use 0w "
                     "as a sentinel")
    if q == "e":
        return done("FLOAT", "copy" if pa.types.is_float32(t) else "cast")
    if q == "f":
        if pa.types.is_decimal(t):
            return done(f"DECIMAL({t.precision},{t.scale})", "copy")
        return done("DOUBLE", "copy" if pa.types.is_float64(t) else "cast")

    # ---- strings
    if q == "g":
        if pa.types.is_fixed_size_binary(t):
            stage = "uuid_string"
        return done("UUID", "uuid")
    if q in ("s", "c"):
        distinct, rows = stats.get("distinct"), stats.get("rows") or 0
        # ids, not categories: mostly unique values, or too many to intern
        if q == "s" and distinct is not None and (
                (distinct >= 1_000 and distinct > 0.5 * rows) or (distinct > 100_000 and distinct > 0.2 * rows)):
            notes.append(f"{distinct} distinct values in {rows} sampled rows: VARCHAR, not SYMBOL")
            return done("VARCHAR", "copy")
        index = "posting" if q == "s" and attr in ("p", "g", "u") else None
        return done("SYMBOL", "cast", index=index)
    if q == "C":
        return done("VARCHAR", "copy")

    # ---- lists
    if q in NUMERIC_LISTS or q == "F":
        if pa.types.is_list(t) or pa.types.is_large_list(t):
            # read_parquet loads an empty list as [null]; stage adds <name>__len
            # so the load can restore []. Integer lists also read wrong values.
            stage = "list"
            if not pa.types.is_float64(t.value_type):
                notes.append(f"list<{t.value_type}> restaged as list<double> (QuestDB arrays are DOUBLE)")
            return done("DOUBLE[]", "list")
    if q == "X" and (pa.types.is_binary(t) or pa.types.is_large_binary(t)):
        return done("BINARY", "copy")
    if q == "S" and (pa.types.is_list(t) or pa.types.is_large_list(t)):
        stage = "sym_list"
        notes.append("symbol list: QuestDB has no string arrays; stored as VARCHAR in q form "
                     "(`a`b; empty list is ''), so `x in tags` becomes a LIKE or string match")
        return done("VARCHAR", "copy")

    notes.append(f"no rule for q type {q!r} with Arrow {t}: loaded as VARCHAR, review")
    stage = "to_string"
    return done("VARCHAR", "copy")
