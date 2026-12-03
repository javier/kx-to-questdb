#!/usr/bin/env python3
"""Check translations for generic SQL where QuestDB has a construct of its own.

Usage: idioms.py TRANSLATIONS_DIR [--ids a,b,...]

Translations must be the SQL a QuestDB engineer would write, not only SQL
that returns q's result (see the kdb-to-questdb skill, "Write QuestDB, not
generic SQL"). This flags, per translation file:

  sample-by     time buckets built with timestamp_floor and GROUP BY
  latest-on     last row per key with row_number() ... = 1, or a GROUP BY
                whose only aggregate is last()
  tick          a >= ... AND < ... range on one column where a TICK
                interval fits
  bind          a Python port that formats values into SQL text
  row-loop      a Python port that walks DataFrame rows (iterrows, .loc[...]):
                100x slower than a loop over lists or arrays
  predicate-order (always an error)  `col = 'x'` before `col IN (SELECT ...)`
                in one query: on an indexed SYMBOL, QuestDB 10.2 drops the
                equality and returns every row the sub-query matches. Fixed in
                the new planner (questdb/questdb#7710), not released yet.
                Put the IN (SELECT ...) first, or use a literal list.

A file that keeps a flagged construct on purpose says why in a comment line
starting `-- idiom:` (`# idiom:` in a Python port); its style findings are
then reported as justified. predicate-order cannot be justified away.
Exit 1 when any unjustified finding or any predicate-order error remains.
"""
import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from kdbmig import journal  # noqa: E402

AGGS = {"sum", "avg", "min", "max", "count", "first", "last", "first_not_null", "last_not_null",
        "count_distinct", "vwap", "twap", "weighted_avg", "stddev", "stddev_samp", "stddev_pop",
        "var_samp", "var_pop", "variance", "corr", "covar_samp", "covar_pop", "ksum", "nsum",
        "string_agg", "array_agg", "percentile_cont", "percentile_disc", "approx_percentile",
        "mode", "arg_max", "arg_min", "median", "bool_and", "bool_or", "bit_and", "bit_or"}


def strip_comments(sql):
    return "\n".join(l.split("--", 1)[0] for l in sql.splitlines())


def check_sql(text):
    """[(rule, message)] for one SQL translation."""
    sql = strip_comments(text)
    up = sql.upper()
    out = []
    if "GROUP BY" in up and re.search(r"timestamp_floor\(\s*'\d*[smhTUn]'", sql):
        out.append(("sample-by", "time buckets from timestamp_floor + GROUP BY: use SAMPLE BY "
                    "(it keeps only buckets with rows, aligned to midnight for strides that divide a day)"))
    # the last row per key: numbered newest first, then only row 1 kept (row_number is also
    # used for run ids, as q's differ: that is not this)
    if (re.search(r"row_number\(\)\s*OVER\s*\(\s*PARTITION BY[^)]*ORDER BY[^)]*\bDESC\b", sql, re.I)
            and re.search(r"\bWHERE\s+\w+\s*=\s*1\b", sql, re.I)):
        out.append(("latest-on", "last row per key with row_number(): use LATEST ON ts PARTITION BY key"))
    if "GROUP BY" in up and "OVER" not in up:
        names = {m.lower() for m in re.findall(r"\b([A-Za-z_]+)\s*\(", sql)} & AGGS
        if names == {"last"}:
            out.append(("latest-on", "GROUP BY with only last(): use LATEST ON ts PARTITION BY key"))
    for m in re.finditer(r"\b(\w+)\s*>=\s*'(\d{4}-\d\d-\d\d[^']*)'\s+AND\s+(\w+)\s*<\s*'", sql):
        if m.group(1) == m.group(3):
            out.append(("tick", f"range on {m.group(1)} from '{m.group(2)}': use a TICK interval "
                        f"({m.group(1)} IN '...;duration', half-open like this range)"))
    for m in re.finditer(r"\b(\w+)\s*=\s*'[^']*'", sql):
        col = m.group(1)
        if re.search(rf"\b{re.escape(col)}\s+IN\s*\(\s*SELECT", sql[m.end():], re.I):
            out.append(("predicate-order", f"{col} = '...' before {col} IN (SELECT ...): QuestDB 10.2 "
                        f"returns wrong rows on an indexed SYMBOL (fixed in questdb/questdb#7710, "
                        f"not released); put the IN (SELECT ...) first or use a literal list"))
            break
    return out


def check_py(text):
    out = []
    if re.search(r"\.query\(\s*f[\"']", text) or re.search(r"\.query\([^)]*\.format\(", text):
        out.append(("bind", "values formatted into SQL text: use bind variables ($1) or DECLARE"))
    if re.search(r"\.(iterrows|itertuples)\(|\.(at|iat|loc|iloc)\[", text):
        out.append(("row-loop", "DataFrame row access in a port: loop over plain lists or numpy arrays "
                    "(column.to_pylist(), .to_numpy()); row access is 100x slower"))
    for m in re.finditer(r"(?:\"\"\"|''')(.*?)(?:\"\"\"|''')", text, re.S):
        if re.search(r"\bSELECT\b", m.group(1), re.I):
            out.extend(f for f in check_sql(m.group(1)) if f[0] != "bind")
    for m in re.finditer(r"([\"'])((?:SELECT|WITH)\b[^\"']*)\1", text, re.I):
        out.extend(check_sql(m.group(2)))
    return list(dict.fromkeys(out))


def check_file(path):
    text = path.read_text()
    justified = bool(re.search(r"^\s*(--|#)\s*idiom:", text, re.M))
    found = check_py(text) if path.suffix == ".py" else check_sql(text)
    seen, res = set(), []
    for rule, msg in found:
        if (rule, msg) in seen:
            continue
        seen.add((rule, msg))
        status = "error" if rule == "predicate-order" else ("justified" if justified else "fix")
        res.append({"rule": rule, "message": msg, "status": status})
    return res


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("translations", type=Path)
    p.add_argument("--ids", help="comma-separated ids (default: every file)")
    a = p.parse_args()
    ids = set(a.ids.split(",")) if a.ids else None
    files = sorted(f for f in a.translations.iterdir()
                   if f.suffix in (".sql", ".py") and (ids is None or f.stem in ids))
    bad = 0
    for f in files:
        res = check_file(f)
        for r in res:
            print(f"{f.stem}: {r['status'].upper()} {r['rule']}: {r['message']}")
        if any(r["status"] in ("fix", "error") for r in res):
            bad += 1
            journal.record("translate", "idiom check flagged a translation", subject=f"query:{f.stem}",
                           input=journal.file_ref(f), output=res, status="needs revision")
    print(f"idioms: {len(files)} translations, {bad} to revise")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
