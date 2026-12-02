#!/usr/bin/env python3
"""Turn the KX NYSE TAQ benchmark parameter files (Apache 2.0,
KxSystems/NYSETAQBenchmarks artifacts/parameters/<size>/) into the harness's
params.json.

Usage: python3 make_params.py PARAMDIR YYYY-MM-DD OUT.json
"""
import json
import sys
from pathlib import Path

src, date, out = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])


def lines(name):
    return [l.strip() for l in (src / f"{name}.txt").read_text().splitlines() if l.strip()]


params = {
    "freqInstr": lines("freqInstr")[0],
    "infreqInstr": lines("infreqInstr")[0],
    "fiftyInstrs": lines("fiftyInstrs"),
    "thousandInfreqInstrs": lines("thousandInfreqInstrs"),
    "date": {"raw": date},
}
out.write_text(json.dumps(params, indent=1) + "\n")
print(f"wrote {out}")
