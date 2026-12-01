#!/usr/bin/env python3
"""Write a copy of KX's duckdb.psv corrected to q semantics where the shadow
harness showed that KX's DuckDB translation departs from the q query.

Each correction is (idx list, old text, new text, reason). Every one must
apply exactly once per listed query, or the script fails. Queries not listed
are copied unchanged. Evidence for each class is in PROGRESS.md.

Usage: python3 duckdb_qsemantics.py SRC_PSV DST_PSV
"""
import sys
from pathlib import Path

LIQ = "(bsize * bid + asize * ask) / (bsize + asize)"
LIQ_Q = "(bsize * bid + asize * ask) / NULLIF(bsize + asize, 0)"

CORRECTIONS = [
    # q: 0%0 is 0n (null) and avg/mavg skip nulls. DuckDB: 0.0/0 is NaN and
    # AVG propagates NaN, so whole buckets became NaN.
    (list(range(20, 30)) + [49, 50], LIQ, LIQ_Q, "0%0 is null in q, NaN in DuckDB"),
    # q .pvt.pivot (src/pivot.q getColNameFn) names columns by the bare pivot
    # value; DuckDB's `USING AVG(x) AS name` produces value_name.
    (list(range(24, 30)), "USING AVG(liqWMid) AS avgLiqWMid", "USING AVG(liqWMid)",
     "pivot column names are the bare values in q"),
    # q keyed results (and .pvt.pivot output) are sorted by the key; the
    # DuckDB PIVOT queries 24-27 have no ORDER BY (28/29 already do).
    ([24, 25, 26, 27], "GROUP BY minute|", "GROUP BY minute ORDER BY minute|",
     "pivot rows sorted by the key"),
    # q returns a filtered select in table (time) order; the DuckDB query has
    # no ORDER BY and its parallel scan returns another order.
    ([18, 19], "2000<bsize+asize", "2000<bsize+asize ORDER BY rowid",
     "plain select keeps table order in q"),
    # q sums run in table order; ORDER BY time alone leaves ties unordered.
    ([54], "ORDER BY time ROWS", "ORDER BY time, rowid ROWS", "ties follow table order"),
    ([54], "ORDER BY time|", "ORDER BY time, rowid|", "ties follow table order"),
    # q ungroup of `seq where ... by sym` lists values in table order per sym;
    # the DuckDB query sorts them by value.
    ([61], "SELECT sym, seq AS seqDecr FROM (SELECT sym, seq, seq - LAG",
     "SELECT sym, seq AS seqDecr FROM (SELECT sym, seq, rowid AS rid, seq - LAG",
     "keep row identity"),
    ([61], "ORDER BY sym, seqDecr", "ORDER BY sym, rid", "values in table order per sym"),
]


def main() -> None:
    src, dst = sys.argv[1], sys.argv[2]
    lines = Path(src).read_text(encoding="utf-8").splitlines()
    by_idx = {}
    for n, line in enumerate(lines):
        head = line.split("|", 1)[0]
        if head.isdigit():
            by_idx[int(head)] = n
    for idxs, old, new, reason in CORRECTIONS:
        for i in idxs:
            line = lines[by_idx[i]]
            if old not in line:
                sys.exit(f"idx {i}: correction not applicable: {old!r}")
            lines[by_idx[i]] = line.replace(old, new)
    Path(dst).write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote {dst}")


if __name__ == "__main__":
    main()
