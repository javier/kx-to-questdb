#!/usr/bin/env python3
"""Report whether a query output CSV is sorted by the given columns
(temporal values normalised as in the plugin harness). Prints the first violation.

Usage: python3 check_sorted.py FILE COL[,COL...]
"""
import csv
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugin" / "scripts"))
from kdbmig.compare import norm, sort_key  # noqa: E402

csv.field_size_limit(1 << 30)


def main() -> None:
    path, cols = sys.argv[1], sys.argv[2].split(",")
    with open(path, newline="") as f:
        r = csv.reader(f)
        header = next(r)
        pos = [header.index(c) for c in cols]
        prev, n = None, 0
        for row in r:
            n += 1
            key = sort_key([norm(row[p]) for p in pos])
            if prev is not None and key < prev:
                print(f"{path}: NOT sorted by {cols} at row {n}: {[row[p] for p in pos]}")
                return
            prev = key
    print(f"{path}: sorted by {cols} ({n} rows)")


if __name__ == "__main__":
    main()
