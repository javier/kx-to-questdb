#!/usr/bin/env python3
"""Compare harness runs: status per query and wall time (seconds for the
/exp export, which includes CSV serialisation, so large results are
dominated by transfer). QuestDB vs QuestDB only.

Usage: python3 compare_runs.py DIR [DIR ...]   (each holds results.jsonl)
Prints a markdown table and a summary of statuses and time ratios
against the first run.
"""
import json
import sys
from pathlib import Path


def load(d: Path) -> dict:
    out = {}
    for line in (d / "results.jsonl").read_text().splitlines():
        r = json.loads(line)
        out[r["idx"]] = r
    return out


def main() -> None:
    dirs = [Path(p) for p in sys.argv[1:]]
    runs = [load(d) for d in dirs]
    names = [d.name for d in dirs]
    idxs = sorted(set().union(*runs))
    print("| idx | " + " | ".join(f"{n} status | {n} s" for n in names) + " |")
    print("|---|" + "---|---|" * len(names))
    for i in idxs:
        cells = []
        for r in runs:
            x = r.get(i, {})
            cells += [x.get("status", "-"), f'{x.get("seconds", float("nan")):.3f}']
        print(f"| {i} | " + " | ".join(cells) + " |")
    print()
    base = runs[0]
    for n, r in zip(names, runs):
        st = {}
        for x in r.values():
            st[x["status"]] = st.get(x["status"], 0) + 1
        tot = sum(x.get("seconds", 0) for x in r.values())
        print(f"- {n}: {json.dumps(st)}, total {tot:.2f} s")
    for n, r in list(zip(names, runs))[1:]:
        faster = [i for i in idxs if i in r and i in base and base[i].get("seconds", 0) > 0.05
                  and r[i].get("seconds", 0) < 0.8 * base[i]["seconds"]]
        slower = [i for i in idxs if i in r and i in base and base[i].get("seconds", 0) > 0.05
                  and r[i].get("seconds", 0) > 1.25 * base[i]["seconds"]]
        print(f"- {n} vs {names[0]} (queries over 50 ms): faster by >20% {faster}; slower by >25% {slower}")


if __name__ == "__main__":
    main()
