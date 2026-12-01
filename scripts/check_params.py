#!/usr/bin/env python3
"""Report how many symbols in each NYSETAQBenchmarks parameter file exist in
the loaded QuestDB trade and quote tables.

Usage: python3 check_params.py PARAM_DIR [--host localhost:9000]
"""
import argparse
import json
import urllib.parse
import urllib.request
from pathlib import Path


def syms(host: str, table: str) -> set:
    q = f"SELECT DISTINCT sym FROM {table}"
    url = f"http://{host}/exec?" + urllib.parse.urlencode({"query": q})
    with urllib.request.urlopen(url) as r:
        return {row[0] for row in json.load(r)["dataset"]}


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("param_dir", type=Path)
    p.add_argument("--host", default="localhost:9000")
    a = p.parse_args()
    have = {t: syms(a.host, t) for t in ("trade", "quote")}
    print(f"distinct syms: trade {len(have['trade'])}, quote {len(have['quote'])}")
    for name in ("freqInstr", "infreqInstr", "fiftyInstrs", "thousandInfreqInstrs"):
        wanted = [l.strip() for l in (a.param_dir / f"{name}.txt").read_text().splitlines() if l.strip()]
        for t in ("trade", "quote"):
            missing = [s for s in wanted if s not in have[t]]
            print(f"{name:22s} {t:5s} {len(wanted) - len(missing):4d}/{len(wanted):4d} present"
                  + (f", e.g. missing {missing[:5]}" if missing else ""))


if __name__ == "__main__":
    main()
