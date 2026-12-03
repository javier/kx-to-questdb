# /// script
# requires-python = ">=3.12"
# dependencies = ["pyarrow==26.0.1", "numpy==2.5.5"]
# ///
"""Client-side cost of one capture export page, without q: a TAQ-like quote
page is encoded as the IPC response kdb+ would send, then timed through the
same steps export_rows runs per page (decode, to_arrow, Parquet write).

Run: uv run results/scale/bench_decode.py [rows ...]   (default 100000 1000000)
"""
import statistics
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "plugin" / "scripts"))
from capture import to_arrow  # noqa: E402
from kdbmig.qipc import QTable, QVector, decode, encode  # noqa: E402

REPEATS = 3


def quote_page(n: int, rng) -> QTable:
    """Columns and q types of a TAQ quote table, sorted sym then time (parted sym)."""
    syms = np.array([f"S{i:04d}" for i in range(909)])  # SIZE=small has 909 quote symbols
    sym = np.sort(rng.choice(syms, n))
    time_ns = np.sort(rng.integers(4 * 3600 * 10**9, 20 * 3600 * 10**9, n)).astype("<i8")
    ex = "".join(rng.choice(list("ABCDJKMNPQTVXYZ"), n))
    cond = "".join(rng.choice(list("ROAB"), n))
    bid = rng.uniform(1, 500, n).round(2)
    ask = (bid + rng.uniform(0.01, 0.5, n)).round(2)
    cols = {
        "time": QVector("n", time_ns),
        "ex": QVector("c", ex),
        "sym": QVector("s", list(sym)),
        "bid": QVector("f", bid),
        "bsize": QVector("i", rng.integers(1, 100, n).astype("<i4")),
        "ask": QVector("f", ask),
        "asize": QVector("i", rng.integers(1, 100, n).astype("<i4")),
        "cond": QVector("c", cond),
        "mmid": QVector("s", list(rng.choice(["", "NSDQ", "ARCA"], n))),
        "seq": QVector("j", np.arange(n, dtype="<i8")),
        "nbbo": QVector("b", rng.integers(0, 2, n).astype("u1")),
        "partts": QVector("n", time_ns - rng.integers(0, 10**6, n)),
    }
    return QTable(list(cols), list(cols.values()))


def bench(n: int, rng, tmp: Path) -> dict:
    msg = encode(quote_page(n, rng), msg_type=2)
    dec, arr, wr = [], [], []
    for _ in range(REPEATS):
        t0 = time.perf_counter()
        r = decode(msg)
        t1 = time.perf_counter()
        table = pa.table({name: to_arrow(col) for name, col in zip(r.columns, r.data)})
        t2 = time.perf_counter()
        pq.write_table(table, tmp / "page.parquet")
        t3 = time.perf_counter()
        dec.append(t1 - t0)
        arr.append(t2 - t1)
        wr.append(t3 - t2)
    d, a, w = statistics.median(dec), statistics.median(arr), statistics.median(wr)
    total = d + a + w
    return {"rows": n, "ipc_mb": len(msg) / 1e6, "decode_s": d, "to_arrow_s": a, "write_s": w,
            "total_s": total, "rows_per_s": n / total, "ipc_mb_per_s": len(msg) / 1e6 / total,
            "parquet_mb": (tmp / "page.parquet").stat().st_size / 1e6}


def main():
    sizes = [int(x) for x in sys.argv[1:]] or [100_000, 1_000_000]
    rng = np.random.default_rng(7)
    print("rows\tipc_MB\tdecode_s\tto_arrow_s\twrite_s\ttotal_s\trows/s\tipc_MB/s\tparquet_MB")
    with tempfile.TemporaryDirectory() as d:
        for n in sizes:
            r = bench(n, rng, Path(d))
            print(f"{r['rows']}\t{r['ipc_mb']:.1f}\t{r['decode_s']:.3f}\t{r['to_arrow_s']:.3f}\t"
                  f"{r['write_s']:.3f}\t{r['total_s']:.3f}\t{r['rows_per_s']:,.0f}\t"
                  f"{r['ipc_mb_per_s']:.1f}\t{r['parquet_mb']:.1f}", flush=True)


if __name__ == "__main__":
    main()
