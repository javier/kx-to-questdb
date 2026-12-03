"""stage's time-order rewrite: a date exported sym-major (an HDB parted on
sym) comes out sorted by time across its files, rows with equal timestamps
in export order, every file with its source's row count, and nothing lost.

Run: uv run --with pyarrow==26.0.1 python3 tests/unit/test_time_order.py
"""
import sys
import tempfile
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "plugin" / "scripts"))
from stage import time_order_date  # noqa: E402

H = 3600 * 10**9


def main():
    # two files, sym-major; times as q timespans (time of day, ns) across hours 9 and 10;
    # ties: AAPL and IBM share 9:00:00.5 and 10:00, IBM has two rows at 9:30
    f1 = {"sym": ["AAPL"] * 4, "time": [9 * H + 5 * 10**8, 9 * H + 7 * 10**8, 10 * H, 10 * H + 1], "n": [1, 2, 3, 4]}
    f2 = {"sym": ["IBM"] * 5, "time": [9 * H, 9 * H + 5 * 10**8, 9 * H + H // 2, 9 * H + H // 2, 10 * H],
          "n": [5, 6, 7, 8, 9]}
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        entries = []
        for i, f in enumerate((f1, f2)):
            src = root / "export" / f"part-{i}.parquet"
            src.parent.mkdir(parents=True, exist_ok=True)
            tbl = pa.table({"sym": f["sym"], "time": pa.array(f["time"], pa.duration("ns")), "n": f["n"]})
            pq.write_table(tbl, src)
            entries.append({"path": str(src.relative_to(root)), "rows": tbl.num_rows, "date": "2026-07-02",
                            "staged": f"stage/part-{i}.parquet"})

        def batches_of(e):
            yield from pq.ParquetFile(root / e["path"]).iter_batches(batch_size=2)  # small batches: buckets span them

        assert time_order_date("t", entries, root, batches_of, "time", force=False) == (2, 0)
        outs = [pq.read_table(root / e["staged"]) for e in entries]
        assert [o.num_rows for o in outs] == [4, 5]  # each file keeps its source's row count
        got = pa.concat_tables(outs)
        assert got.column("time").cast(pa.int64()).to_pylist() == sorted(f1["time"] + f2["time"])
        # equal timestamps keep export order: AAPL (file 1) before IBM (file 2); IBM's two 9:30 rows in order
        n = got.column("n").to_pylist()
        assert n == [5, 1, 6, 2, 7, 8, 3, 9, 4], n
        assert not any(p.name.startswith(".") for p in (root / "stage").iterdir())  # temporary buckets removed
        assert time_order_date("t", entries, root, batches_of, "time", force=False) == (0, 2)  # kept
    print("time order: one date sorted by time across its files, ties in export order, counts kept")


if __name__ == "__main__":
    main()
