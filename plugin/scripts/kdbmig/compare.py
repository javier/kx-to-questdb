"""Result comparison for the shadow-query harness.

Rules follow KX's compareOutput.q (same row count, same column names in any
order, cells compared in row order, floats within 5e-5) plus normalisation of
how each engine writes values:
  temporals  q (2026.07.01D09:30:00.000000001, 2026.07.01, 2026.07m,
             0D09:30:00.000000001, 09:30:00.000, 09:30) and ISO
             (2026-07-01T09:30:00.000000001Z) parse to (days or None, ns).
             A value without a date (q time, timespan, minute) matches any
             value with the same time of day: q returns `time` as a timespan
             where QuestDB holds date + time. A dateless span also matches a
             plain integer of the same nanoseconds (durations kept as LONG).
  booleans   true/false -> 1/0
  nulls      '', nan, null, q 0N... -> null
  floats     abs 5e-5 or rel 1e-6; 0w / -0w are infinities
"""
import csv
import math
from pathlib import Path

from .qtypes import parse_temporal

csv.field_size_limit(1 << 30)
FLOAT_ABS = 5e-5
FLOAT_REL = 1e-6
NULLS = {"", "nan", "-nan", "null", "none", "0n", "0nf", "0ne", "0ni", "0nj", "0nh", "0np",
         "0nd", "0nm", "0nn", "0nt", "0nu", "0nv", "0nz", "0ng"}
INF = {"0w": math.inf, "-0w": -math.inf, "infinity": math.inf, "-infinity": -math.inf,
       "inf": math.inf, "-inf": -math.inf}


def norm(v: str):
    """'' for null, ('t', days|None, ns) for temporals, float for numbers,
    str otherwise."""
    v = v.strip()
    lv = v.lower()
    if lv in NULLS:
        return ""
    if lv == "true":
        return 1.0
    if lv == "false":
        return 0.0
    if lv in INF:
        return INF[lv]
    if ":" in v or "." in v or "-" in v or v.endswith("m"):
        t = parse_temporal(v)
        if t is not None:
            return ("t", t[0], t[1])
    try:
        f = float(v)
        return "" if math.isnan(f) else f
    except ValueError:
        # QuestDB /exp writes a newline inside a value as \n; q keeps it raw
        return v.replace("\r\n", "\\n").replace("\n", "\\n")


def eq(a, b, rel: float = None) -> bool:
    rel = FLOAT_REL if rel is None else rel
    # QuestDB's CSV export prints an infinite double as an empty cell, so a q
    # 0w can only be matched against ''. Known blind spot: a real null where
    # q has 0w also passes.
    if (a == "" and isinstance(b, float) and math.isinf(b)) or (
            b == "" and isinstance(a, float) and math.isinf(a)):
        return True
    if isinstance(a, float) and isinstance(b, float):
        if math.isinf(a) or math.isinf(b):
            return a == b
        d = abs(a - b)
        return d < FLOAT_ABS or d <= rel * max(abs(a), abs(b))
    if isinstance(a, tuple) and isinstance(b, tuple):
        if a[2] != b[2]:
            return False
        return a[1] is None or b[1] is None or a[1] == b[1]
    if isinstance(a, tuple) and isinstance(b, float):
        return a[1] is None and a[2] == b
    if isinstance(b, tuple) and isinstance(a, float):
        return b[1] is None and b[2] == a
    return a == b


def sort_key(row):
    out = []
    for v in row:
        if isinstance(v, float):
            out.append((1, round(v, 4) if not math.isinf(v) else v, ""))
        elif isinstance(v, tuple):
            out.append((1, v[2], ""))  # dateless spans sort with plain integers
        elif v == "":
            out.append((0, 0, ""))
        else:
            out.append((3, 0, v))
    return out


def load_rows(path: Path, pos=None):
    with open(path, newline="") as f:
        r = csv.reader(f)
        next(r, None)
        if pos is None:
            return [[norm(v) for v in row] for row in r]
        return [[norm(row[p]) for p in pos] for row in r]


def unordered(ref_path: Path, got_path: Path, pos, cols, rel: float = None) -> dict:
    a = sorted(load_rows(ref_path), key=sort_key)
    b = sorted(load_rows(got_path, pos), key=sort_key)
    if len(a) != len(b):
        return {"status": "FAIL", "reason": "rowcount", "ref_rows": len(a), "got_rows": len(b)}
    for n, (x, y) in enumerate(zip(a, b), 1):
        for i, (u, v) in enumerate(zip(x, y)):
            if not eq(u, v, rel):
                return {"status": "FAIL", "reason": "value (unordered)", "sorted_row": n,
                        "column": cols[i], "ref": show(u), "got": show(v)}
    return {"status": "PASS", "rows": len(a), "unordered": True}


def show(v):
    if isinstance(v, tuple):
        return f"temporal(days={v[1]}, ns={v[2]})"
    return v


def compare(ref_path: Path, got_path: Path, ordered: bool, unordered_limit_mb: int = 200,
            float_rel: float = None) -> dict:
    with open(ref_path, newline="") as fr, open(got_path, newline="") as fg:
        rr, rg = csv.reader(fr), csv.reader(fg)
        ref_cols = [c.strip() for c in next(rr, [])]
        got_cols = [c.strip() for c in next(rg, [])]
        if sorted(ref_cols) != sorted(got_cols):
            return {"status": "FAIL", "reason": "columns", "ref_columns": ref_cols,
                    "got_columns": got_cols,
                    "missing": [c for c in ref_cols if c not in got_cols],
                    "extra": [c for c in got_cols if c not in ref_cols]}
        pos = [got_cols.index(c) for c in ref_cols]
        if not ordered:
            return unordered(ref_path, got_path, pos, ref_cols, float_rel)
        n = 0
        for rrow, grow in zip(rr, rg):
            n += 1
            for i, c in enumerate(ref_cols):
                if not eq(norm(rrow[i]), norm(grow[pos[i]]), float_rel):
                    res = {"status": "FAIL", "reason": "value", "row": n, "column": c,
                           "ref": rrow[i], "got": grow[pos[i]],
                           "ref_row": dict(zip(ref_cols, rrow)),
                           "got_row": {k: grow[pos[j]] for j, k in enumerate(ref_cols)}}
                    return maybe_order_only(ref_path, got_path, pos, ref_cols, res, unordered_limit_mb, float_rel)
        rest_r = sum(1 for _ in rr)
        rest_g = sum(1 for _ in rg)
        if rest_r or rest_g:
            return {"status": "FAIL", "reason": "rowcount", "ref_rows": n + rest_r, "got_rows": n + rest_g}
        return {"status": "PASS", "rows": n}


def maybe_order_only(ref_path, got_path, pos, cols, res, limit_mb, rel=None):
    size = max(ref_path.stat().st_size, got_path.stat().st_size) / 1e6
    if size > limit_mb:
        res["order_check"] = f"skipped ({size:.0f} MB)"
        return res
    u = unordered(ref_path, got_path, pos, cols, rel)
    if u["status"] == "PASS":
        res["status"] = "ORDER"
        res["reason"] = "same rows, different order"
    return res
