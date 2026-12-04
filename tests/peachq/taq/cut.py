"""Cut the downloaded TAQ tiny quotes to a few time windows, as plain PSVs
named like NYSE's (so KX's converter and our q loader read them unchanged).

Windows cover every time filter in the 84 queries (before 08:00, 08:00-08:15,
08:30-08:35, 10:00:00-10:00:10, 16:20-16:30) with margin; whole-day queries
see the same cut on both sides, which is all the comparison needs. Rows keep
file order. The END trailer is dropped (as KX's getPSVs does); the trade file
was already filtered to Z symbols by fetch.py, which drops it.

  python3 -I cut.py RAW OUT DATE
"""
import gzip
import os
import sys

raw, out, date = sys.argv[1], sys.argv[2], sys.argv[3]
os.makedirs(out, exist_ok=True)
WINDOWS = [("075000000000000", "084000000000000"),
           ("095950000000000", "100020000000000"),
           ("161500000000000", "163500000000000")]


def keep(t: str) -> bool:
    return any(lo <= t <= hi for lo, hi in WINDOWS)


def cut(src, dst, filt, trailer):
    if not os.path.exists(os.path.join(raw, src)):
        print(f"{src}: not downloaded yet, skipped", flush=True)
        return
    n = k = 0
    with gzip.open(os.path.join(raw, src), "rt", encoding="latin1", newline="") as f, \
            open(os.path.join(out, dst), "w", encoding="latin1", newline="") as g:
        g.write(f.readline())
        prev = None
        for line in f:  # lag one line, so the last can be checked as the trailer
            if prev is not None:
                n += 1
                if filt(prev):
                    g.write(prev)
                    k += 1
            prev = line
        if prev is not None:
            if trailer:
                if not prev.startswith("END"):
                    sys.exit(f"{src}: last line is not the END trailer: {prev[:60]!r}")
            else:
                n += 1
                if filt(prev):
                    g.write(prev)
                    k += 1
    print(f"{dst}: kept {k:,} of {n:,}", flush=True)


cut(f"EQY_US_ALL_REF_MASTER_{date}.gz", f"EQY_US_ALL_REF_MASTER_{date}.psv", lambda l: True, True)
cut(f"SPLITS_US_ALL_BBO_Z_{date}.gz", f"SPLITS_US_ALL_BBO_Z_{date}.psv", lambda l: keep(l[:15]), True)
# trades: the whole day (762,667 Z rows is small); only quotes need the cut
cut(f"EQY_US_ALL_TRADE_Z_{date}.gz", f"EQY_US_ALL_TRADE_{date}.psv", lambda l: True, False)
