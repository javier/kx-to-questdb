"""q types: `meta` parsing, q text values, and the q to QuestDB type rules.

Nothing here runs q. `meta` output and q CSV text are parsed from files the
kdb+ side produced.
"""
import csv
import datetime as dt
import io
import re

Q_EPOCH = dt.date(2000, 1, 1)
Q_EPOCH_NS = 946_684_800_000_000_000  # 2000.01.01 in Unix ns
DAY_NS = 86_400_000_000_000

# q type char -> (q name, unit in ns for temporal integers)
Q_NAMES = {
    "b": "boolean", "g": "guid", "x": "byte", "h": "short", "i": "int", "j": "long",
    "e": "real", "f": "float", "c": "char", "s": "symbol", "C": "string",
    "p": "timestamp", "m": "month", "d": "date", "z": "datetime", "n": "timespan",
    "u": "minute", "v": "second", "t": "time",
    "B": "boolean list", "X": "byte list", "H": "short list", "I": "int list",
    "J": "long list", "E": "real list", "F": "float list", "S": "symbol list",
    "P": "timestamp list", "D": "date list", " ": "mixed list",
}
TIME_OF_DAY = {"n": 1, "t": 1_000_000, "v": 1_000_000_000, "u": 60_000_000_000}
NUMERIC_LISTS = set("HIJEF")


def parse_meta(text: str) -> list:
    """Parse kdb+ `meta t` output. Accepts the q console rendering

        c    | t f a
        -----| -----
        time | n
        sym  | s   p

    or CSV with header c,t,f,a (e.g. `save` of `0!meta t`). Returns a list of
    dicts {c, t, f, a} in column order."""
    lines = [l.rstrip("\n") for l in text.splitlines() if l.strip()]
    if not lines:
        return []
    if "|" in lines[0]:
        head = lines[0].split("|", 1)[1]
        tpos, fpos, apos = head.index("t"), head.index("f"), head.index("a")
        out = []
        for l in lines[1:]:
            if set(l.replace("|", "").replace(" ", "")) <= {"-"}:
                continue
            name, right = l.split("|", 1)
            right = right.ljust(apos + 1)
            out.append({"c": name.strip(), "t": right[tpos].strip(),
                        "f": right[fpos:apos].strip(), "a": right[apos:].strip()})
        return out
    # a blank t (meta could not type the column: q/ref/meta reads only the first
    # item) is returned as "", so callers infer the type from the data
    rows = list(csv.DictReader(io.StringIO("\n".join(lines))))
    return [{"c": r["c"].strip(), "t": (r.get("t") or "").strip()[:1],
             "f": (r.get("f") or "").strip(), "a": (r.get("a") or "").strip()} for r in rows]


# ---------------------------------------------------------------- q text values

RE_Q_TS = re.compile(r"^(\d{4})[.-](\d\d)[.-](\d\d)[DT ](\d\d):(\d\d)(?::(\d\d)(?:\.(\d{1,9}))?)?Z?$")
RE_Q_DATE = re.compile(r"^(\d{4})[.-](\d\d)[.-](\d\d)$")
# q month: 2026.07m; ISO month: 2026-07 (2026.07 without m is a float, not a month)
RE_Q_MONTH = re.compile(r"^(\d{4})(?:\.(\d\d)m|-(\d\d)m?)$")
RE_Q_SPAN = re.compile(r"^(-)?(?:(\d+)D)?(\d\d):(\d\d)(?::(\d\d)(?:\.(\d{1,9}))?)?$")
Q_NULL_TEXT = {"", "0n", "0N", "0Nh", "0Ni", "0Nj", "0Ne", "0Nf", "0Np", "0Nd", "0Nm",
               "0Nn", "0Nt", "0Nu", "0Nv", "0Nz", "0Ng", "0Nc"}


def _frac_ns(frac):
    return int(frac.ljust(9, "0")) if frac else 0


def parse_temporal(v: str):
    """q or ISO temporal text -> (days since 1970 or None, ns since midnight or
    total ns for spans). Returns None if v is not temporal."""
    m = RE_Q_TS.match(v)
    if m:
        y, mo, d, h, mi, s, frac = m.groups()
        days = (dt.date(int(y), int(mo), int(d)) - dt.date(1970, 1, 1)).days
        return days, ((int(h) * 60 + int(mi)) * 60 + int(s or 0)) * 10**9 + _frac_ns(frac)
    m = RE_Q_DATE.match(v)
    if m:
        y, mo, d = m.groups()
        return (dt.date(int(y), int(mo), int(d)) - dt.date(1970, 1, 1)).days, 0
    m = RE_Q_MONTH.match(v)
    if m:
        y, mo1, mo2 = m.groups()
        return (dt.date(int(y), int(mo1 or mo2), 1) - dt.date(1970, 1, 1)).days, 0
    m = RE_Q_SPAN.match(v)
    if m:
        neg, days, h, mi, s, frac = m.groups()
        ns = (((int(days or 0) * 24 + int(h)) * 60 + int(mi)) * 60 + int(s or 0)) * 10**9 + _frac_ns(frac)
        return None, -ns if neg else ns
    return None


def parse_q_value(v: str, t: str):
    """Parse one q CSV text value of q type char t into a Python value
    suitable for pyarrow. Nulls become None."""
    v = v.strip()
    if t in "HIJEF":  # numeric list as text: items separated by spaces
        return [parse_q_value(x, t.lower()) for x in v.split()]
    if t == "S":      # symbol list in q form: `a`b`c
        return [] if not v else v.lstrip("`").split("`")
    if v in Q_NULL_TEXT and t not in "sC":
        return None
    if t in "sC":
        return v if v != "" or t == "C" else None
    if t == "c":
        return None if v in ("", " ") else v
    if t == "b":
        return v in ("1", "1b", "true", "True")
    if t == "x":  # q's text form of a byte is two hex digits ("X"$"42" is 0x42, q/ref/tok)
        return int(v[2:] if v.startswith("0x") else v, 16)
    if t in "hij":
        if v in ("0W", "0Wj", "0Wi", "0Wh"):
            return None
        return int(v)
    if t in "ef":
        if v in ("0w", "0We", "0Wf"):
            return float("inf")
        if v in ("-0w", "-0We", "-0Wf"):
            return float("-inf")
        return float(v)
    if t == "g":
        return v
    if t in "pdmz":
        days, ns = parse_temporal(v)
        if t == "p" or t == "z":
            return days * DAY_NS + ns
        return days
    if t in TIME_OF_DAY:
        r = parse_temporal(v)
        if r is None:  # bare number of units
            return int(v) * TIME_OF_DAY[t]
        return r[1]
    raise ValueError(f"unsupported q type {t!r} for value {v!r}")


def infer_q_type(values: list) -> str:
    """Infer a q type char from q CSV text when no `meta` is available."""
    vals = [v.strip() for v in values if v.strip() and v.strip() not in Q_NULL_TEXT]
    if not vals:
        return "s"

    def all_match(f):
        return all(f(v) for v in vals)

    if all_match(lambda v: v in ("0", "1", "true", "false")) and any(v in ("true", "false") for v in vals):
        return "b"
    # kdb+-loadable CSV writes booleans as 1/0 (KxSystems/NYSETAQBenchmarks)
    # and a boolean has no null (code.kx.com/q/basics/datatypes): a column of only 0
    # and 1 with no empty cells is taken as boolean (meta overrides this)
    if len(vals) == len(values) and set(vals) <= {"0", "1"}:
        return "b"
    if all_match(lambda v: re.fullmatch(r"-?\d+", v)):
        return "j"
    if all_match(lambda v: re.fullmatch(r"-?(\d+\.?\d*([eE][-+]?\d+)?|0w|-0w)", v)):
        return "f"
    if all_match(RE_Q_TS.match):
        return "p"
    if all_match(RE_Q_DATE.match):
        return "d"
    if all_match(RE_Q_MONTH.match):
        return "m"
    if all_match(lambda v: re.fullmatch(r"\d\d:\d\d", v)):
        return "u"
    if all_match(lambda v: re.fullmatch(r"\d\d:\d\d:\d\d", v)):
        return "v"
    if all_match(lambda v: re.fullmatch(r"\d\d:\d\d:\d\d\.\d{3}", v)):
        return "t"
    if all_match(RE_Q_SPAN.match):
        return "n"
    if all_match(lambda v: re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", v)):
        return "g"
    if all_match(lambda v: len(v) == 1):
        return "c"
    return "s"
