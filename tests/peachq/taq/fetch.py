"""Fetch NYSE TAQ tiny (Z symbols) for one date into OUT, with a disk cap.

Quotes (Z split file) and the reference master are saved as downloaded
(gzip). The whole-market trade file is streamed and decompressed in memory;
only the header and rows whose Symbol (3rd column) starts with Z are kept,
written gzip-compressed. Stops as soon as bytes on disk pass CAP_MB.

  python3 -I fetch.py OUT DATE [CAP_MB]
"""
import gzip
import os
import sys
import time
import urllib.request

PREFIX = "https://ftp.nyse.com/Historical%20Data%20Samples/DAILY%20TAQ/"
out, date = sys.argv[1], sys.argv[2]
cap = int(sys.argv[3] if len(sys.argv) > 3 else 1024) * 2**20
os.makedirs(out, exist_ok=True)


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def on_disk():
    return sum(os.path.getsize(os.path.join(out, f)) for f in os.listdir(out))


def guard():
    if on_disk() > cap:
        sys.exit(f"STOP: {out} holds more than the cap ({cap >> 20} MB)")


def stream(name):
    return urllib.request.urlopen(urllib.request.Request(PREFIX + name, headers={"User-Agent": "taq-fetch"}),
                                  timeout=120)


def raw(kind):
    name = f"{kind}_{date}.gz"
    dest = os.path.join(out, name)
    if os.path.exists(dest):
        log("have", dest)
        return
    log("get", name)
    with stream(name) as r, open(dest + ".part", "wb") as f:
        n = 0
        while chunk := r.read(1 << 20):
            f.write(chunk)
            n += 1
            if n % 16 == 0:
                guard()
    os.rename(dest + ".part", dest)
    log("done", dest, os.path.getsize(dest) >> 20, "MB")


raw("EQY_US_ALL_REF_MASTER")
raw("SPLITS_US_ALL_BBO_Z")
guard()

name = f"EQY_US_ALL_TRADE_{date}.gz"
dest = os.path.join(out, f"EQY_US_ALL_TRADE_Z_{date}.gz")
if not os.path.exists(dest):
    log("stream", name, "keeping Symbol Z*")
    seen = kept = 0
    t0 = time.time()
    with stream(name) as r, gzip.GzipFile(fileobj=r) as g, gzip.open(dest + ".part", "wb") as f:
        f.write(g.readline())
        for line in g:
            seen += 1
            parts = line.split(b"|", 3)
            if len(parts) > 2 and parts[2][:1] == b"Z":
                f.write(line)
                kept += 1
            if seen % 5_000_000 == 0:
                guard()
                log(f"read {seen:,} rows, kept {kept:,}, on disk {on_disk() >> 20} MB, {time.time() - t0:.0f} s")
    os.rename(dest + ".part", dest)
    log("done", dest, f"kept {kept:,} of {seen:,}", os.path.getsize(dest) >> 20, "MB")
guard()
log("TOTAL on disk", on_disk() >> 20, "MB")
print("FETCH OK")
