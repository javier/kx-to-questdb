"""Replace a kdb+ tickerplant subscriber (`.u.sub` plus an `upd` callback)
with polling over QWP: QuestDB has no push to clients.

A plain `WHERE ts > last` poll loses rows: a row that arrives late with an
older timestamp, or a second row with an already-seen timestamp committed
after the poll. Subscriber therefore reads back a lookback window on every
poll and hands over only rows whose key it has not handled, keeping keys for
the window only.

    import questdb
    from kdbmig.subscribe import Subscriber

    with questdb.connect("ws::addr=localhost:9000;") as db:
        sub = Subscriber(db, "trade", ts="time", key=["time", "sym", "seq"], lookback="5s")
        sub.run(upd, every=0.5)       # upd(arrow_table) does what the q upd callback did

Choose `key` so that it identifies a row (a sequence number from the feed,
or every column if nothing else does) and `lookback` longer than the latest
a row can arrive. Delivery is at-least-once across restarts: persist
`sub.last_ns` to resume, and make `upd` idempotent.
"""
import re
import time

import pyarrow as pa

from kdbmig.qdb import ident

UNITS = {"ms": 10**6, "s": 10**9, "m": 60 * 10**9, "h": 3600 * 10**9}


def nanos(span) -> int:
    if isinstance(span, int):
        return span
    m = re.fullmatch(r"(\d+)(ms|s|m|h)", span)
    if not m:
        raise ValueError(f"lookback {span!r}: use an integer of nanoseconds or e.g. 500ms, 5s, 2m")
    return int(m.group(1)) * UNITS[m.group(2)]


class Subscriber:
    def __init__(self, db, table: str, ts: str, key: list, lookback="5s", columns="*", where: str = None,
                 last_ns: int = None):
        self.db, self.ts, self.key = db, ts, list(key)
        self.lookback = nanos(lookback)
        cond = f" AND ({where})" if where else ""
        self.sql = (f"SELECT {columns} FROM {ident(table)} WHERE {ident(ts)} >= $1::timestamp_ns{cond} "
                    f"ORDER BY {ident(ts)}")
        self.seen = set()
        if last_ns is None:  # start from now: the latest row already in the table
            t = db.query(f"SELECT max({ident(ts)}) m FROM {ident(table)}").to_arrow()
            v = t.column(0).cast(pa.int64())[0].as_py() if t.num_rows else None
            last_ns = v if v is not None else 0
            self._prime = True
        else:
            self._prime = False
        self.last_ns = last_ns

    def poll(self) -> pa.Table:
        """New rows since the last poll, in timestamp order."""
        t = self.db.query(self.sql, [self.last_ns - self.lookback]).to_arrow()
        cols = [t.column(k).cast(pa.int64()) if pa.types.is_timestamp(t.column(k).type) else t.column(k)
                for k in self.key]
        keys = list(zip(*(c.to_pylist() for c in cols))) if t.num_rows else []
        fresh = [i for i, k in enumerate(keys) if k not in self.seen]
        self.seen.update(keys)
        tsv = t.column(self.ts).cast(pa.int64()).to_pylist() if t.num_rows else []
        if tsv:
            self.last_ns = max(self.last_ns, max(tsv))
        edge = self.last_ns - self.lookback
        ti = self.key.index(self.ts) if self.ts in self.key else None
        if ti is not None:  # forget keys older than the window
            self.seen = {k for k in self.seen if k[ti] is None or k[ti] >= edge}
        if self._prime:  # the first poll only learns what is already there
            self._prime = False
            return t.slice(0, 0)
        return t.take(pa.array(fresh, pa.int64()))

    def run(self, upd, every: float = 0.5, stop=lambda: False):
        while not stop():
            t = self.poll()
            if t.num_rows:
                upd(t)
            time.sleep(every)
