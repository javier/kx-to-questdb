# /// script
# requires-python = ">=3.12"
# dependencies = ["questdb==6.1.0", "pyarrow==26.0.1", "numpy==2.5.5"]
# ///
"""kdbmig.subscribe against a QuestDB: rows published after the subscriber
starts are handed over once each, in order, including a late row with an
older timestamp and a second row sharing a timestamp; rows already in the
table at start are not. Creates and drops the table kdbmig_sub_test.

Run: uv run tests/clients/test_subscribe.py [host:port, default localhost:9000]
"""
import sys
from pathlib import Path

import questdb
from questdb import TimestampNanos

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "plugin" / "scripts"))
from kdbmig.subscribe import Subscriber  # noqa: E402

HOST = sys.argv[1] if len(sys.argv) > 1 else "localhost:9000"
T = "kdbmig_sub_test"
BASE = 1_782_900_000_000_000_000


def main():
    with questdb.connect(f"ws::addr={HOST};") as db:
        db.execute(f"DROP TABLE IF EXISTS {T}")
        db.execute(f"CREATE TABLE {T} (time TIMESTAMP_NS, sym SYMBOL, seq LONG, px DOUBLE) "
                   f"TIMESTAMP(time) PARTITION BY DAY")

        def publish(rows):
            with db.sender() as s:
                for ts, sym, seq in rows:
                    s.row(T, symbols={"sym": sym}, columns={"seq": seq, "px": float(seq)}, at=TimestampNanos(ts))
                s.flush(wait=True)
            db.query(f"SELECT wait_wal_table('{T}')").to_arrow()

        publish([(BASE + 1, "OLD", 1)])  # already there when the subscriber starts
        sub = Subscriber(db, T, ts="time", key=["time", "sym", "seq"], lookback="5s")
        got = []

        def step():
            t = sub.poll()
            got.extend(t.column("seq").to_pylist())
            return t.num_rows

        assert step() == 0, "rows present at start must not be handed over"
        publish([(BASE + 10, "A", 2), (BASE + 20, "B", 3)])
        assert step() == 2
        publish([(BASE + 20, "C", 4)])          # same timestamp as one already handed over
        assert step() == 1
        publish([(BASE + 15, "LATE", 5)])       # older than the last seen timestamp
        assert step() == 1
        assert step() == 0                      # nothing new: nothing repeated
        assert got == [2, 3, 4, 5], got
        publish([(BASE + 10 - 6 * 10**9, "TOO_LATE", 6)])  # beyond the 5 s lookback: documented loss
        assert step() == 0
        db.execute(f"DROP TABLE {T}")
    print("subscribe: new, tied and late rows handed over once each; rows beyond the lookback are not")


if __name__ == "__main__":
    main()
