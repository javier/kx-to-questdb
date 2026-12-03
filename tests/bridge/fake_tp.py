"""A stand-in kdb+ tickerplant for testing bridge.py without q, following
KX's documentation (code.kx.com/q/architecture/uq, tickq):

  .u.d                     the current date
  .u.sub[`t;`]             returns (`t; empty schema table), then the
                           tickerplant publishes asynchronously: upd[`t; data]
                           with data a table whose first columns are time
                           (timespan, time of day of .u.d) and sym
  .u.end[date]             sent asynchronously at end of day

Tables follow the schema example on the tick.q page. Publishing starts as
soon as a table is subscribed, before the next .u.sub is answered, as a live
tickerplant would. Two days are published: three batches on 2026.07.02, end
of day, two batches on 2026.07.03.

  fake_tp.py serve PORTFILE [--quiet]      (--quiet: answer, publish nothing)
  fake_tp.py history DIR                   a day of history (2026.07.01) as
                                           capture would export it, and meta/
  fake_tp.py expected FILE                 the rows QuestDB must hold for the
                                           published days, as JSON
  fake_tp.py refill DIR                    2026.07.02 as the HDB holds it after
                                           end of day, as capture exports it
"""
import datetime as dt
import json
import socket
import struct
import sys
import threading
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "plugin" / "scripts"))
from kdbmig.qipc import QAtom, QTable, QVector, decode, encode, encode_error  # noqa: E402

DAY0 = dt.date(2000, 1, 1)
SCHEMA = {  # name -> (q type, numpy dtype)
    "brt_trade": [("time", "n"), ("sym", "s"), ("price", "f"), ("size", "i"), ("side", "c")],
    "brt_quote": [("time", "n"), ("sym", "s"), ("bid", "f"), ("ask", "f"), ("bsize", "j"), ("asize", "j")],
}
SYMS = ["AAPL", "IBM", "MSFT"]


def batch(table, day, k, rows=3):
    """Deterministic rows: batch k of a day, time of day 09:00 + k minutes + i seconds."""
    rs = np.random.RandomState((len(table) * 1_000_003 + day.toordinal() * 31 + k) % 2**31)  # same in every process
    t = np.array([(9 * 3600 + k * 60 + i) * 10**9 + i * 1000 for i in range(rows)], np.int64)
    sym = [SYMS[(k + i) % 3] for i in range(rows)]
    if table == "brt_trade":
        cols = [QVector("n", t), QVector("s", sym), QVector("f", np.round(100 + rs.rand(rows), 4)),
                QVector("i", rs.randint(1, 1000, rows).astype(np.int32)), QVector("c", "".join(rs.choice(list("BS"), rows)))]
    else:
        bid = np.round(99 + rs.rand(rows), 4)
        cols = [QVector("n", t), QVector("s", sym), QVector("f", bid), QVector("f", np.round(bid + 0.05, 4)),
                QVector("j", rs.randint(1, 500, rows).astype(np.int64)), QVector("j", rs.randint(1, 500, rows).astype(np.int64))]
    return QTable([c for c, _ in SCHEMA[table]], cols)


PLAN = [(dt.date(2026, 7, 2), k) for k in range(3)] + [("end", dt.date(2026, 7, 2))] + \
       [(dt.date(2026, 7, 3), k) for k in range(2)]


def empty(table):
    """The schema reply: an empty table with the right column types."""
    dtypes = {"n": np.int64, "f": np.float64, "i": np.int32, "j": np.int64}
    cols = []
    for _, t in SCHEMA[table]:
        cols.append(QVector("s", []) if t == "s" else QVector("c", "") if t == "c"
                    else QVector(t, np.array([], dtypes[t])))
    return QTable([c for c, _ in SCHEMA[table]], cols)


def recv_exact(s, n):
    buf = b""
    while len(buf) < n:
        c = s.recv(n - len(buf))
        if not c:
            raise ConnectionError
        buf += c
    return buf


def serve_one(s, quiet):
    with s:
        while recv_exact(s, 1) != b"\x00":
            pass
        s.sendall(bytes([3]))
        subscribed = []

        def publish(t, upto=None):
            for item in PLAN[:upto]:
                if item[0] == "end":
                    continue
                s.sendall(encode([QAtom("s", "upd"), QAtom("s", t), batch(t, *item)], msg_type=0))

        while True:
            try:
                head = recv_exact(s, 8)
            except ConnectionError:
                return
            req = decode(head + recv_exact(s, struct.unpack("<i", head[4:8])[0] - 8))
            text = req.data.strip() if isinstance(req, QVector) else ""
            if text == ".u.d":
                s.sendall(encode(QAtom("d", (dt.date(2026, 7, 2) - DAY0).days), msg_type=2))
            elif text.startswith(".u.sub[`") and text[8:].split(";")[0] in SCHEMA:
                t = text[8:].split(";")[0]
                s.sendall(encode([QAtom("s", t), empty(t)], msg_type=2))
                subscribed.append(t)
                if not quiet:
                    publish(t, upto=2)  # before the next request is answered
                    if len(subscribed) == len(SCHEMA):
                        for item in PLAN[2:]:
                            if item[0] == "end":
                                msg = [QAtom("s", ".u.end"), QAtom("d", (item[1] - DAY0).days)]
                                s.sendall(encode(msg, msg_type=0))
                                continue
                            for tt in subscribed:
                                s.sendall(encode([QAtom("s", "upd"), QAtom("s", tt), batch(tt, *item)], msg_type=0))
            else:
                s.sendall(encode_error(f"fake tickerplant has no answer for: {text or req!r}"))


def serve(portfile, quiet):
    srv = socket.create_server(("127.0.0.1", 0))
    Path(portfile).write_text(str(srv.getsockname()[1]))
    while True:
        conn, _ = srv.accept()
        threading.Thread(target=serve_one, args=(conn, quiet), daemon=True).start()


def write_day(out, day, batches):
    """One day of every table as capture exports a partition: q columns
    through capture's own to_arrow, batches concatenated in publishing order."""
    from capture import to_arrow
    import pyarrow as pa
    import pyarrow.parquet as pq
    for t, cols in SCHEMA.items():
        d = Path(out) / "export" / t / f"{day:%Y.%m.%d}"
        d.mkdir(parents=True, exist_ok=True)
        types = dict(cols)
        parts = [pa.table({n: to_arrow(v, types[n]) for n, v in zip(b.columns, b.data)}) for b in batches(t)]
        pq.write_table(pa.concat_tables(parts), d / "part-000000.parquet")


def history(out):
    """2026.07.01 for both tables, written by capture's own to_arrow and q text."""
    from capture import write_q_csv
    out = Path(out)
    write_day(out, dt.date(2026, 7, 1), lambda t: [batch(t, dt.date(2026, 7, 1), 0, rows=5)])
    for t, cols in SCHEMA.items():
        meta = [("date", "d", "")] + [(n, q, "g" if n == "sym" else "") for n, q in cols]
        write_q_csv(QTable(["c", "t", "f", "a"], [QVector("s", [m[0] for m in meta]),
                                                  QVector("c", "".join(m[1] for m in meta)),
                                                  QVector("s", [""] * len(meta)), QVector("s", [m[2] for m in meta])]),
                    out / "meta" / f"{t}.csv")


def expected(path):
    """Rows per table for the published days: [ns since 1970 (date + time of day), sym, other values...]."""
    out = {}
    for t in SCHEMA:
        rows = []
        for item in PLAN:
            if item[0] == "end":
                continue
            day, k = item
            b = batch(t, day, k)
            n = len(b.data[0].data)
            day_ns = (day - dt.date(1970, 1, 1)).days * 86_400 * 10**9
            for i in range(n):
                vals = []
                for col in b.data[2:]:
                    v = col.data[i]
                    vals.append(v if isinstance(v, str) else (float(v) if col.t == "f" else int(v)))
                rows.append([day_ns + int(b.data[0].data[i]), b.data[1].data[i], *vals])
        out[t] = rows
    Path(path).write_text(json.dumps(out, indent=1))


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "serve":
        serve(sys.argv[2], "--quiet" in sys.argv)
    elif cmd == "history":
        history(sys.argv[2])
    elif cmd == "expected":
        expected(sys.argv[2])
    elif cmd == "refill":  # 2026.07.02 as the HDB holds it after end of day: the rows published that day
        day = dt.date(2026, 7, 2)
        write_day(sys.argv[2], day, lambda t: [batch(t, *it) for it in PLAN if it[0] == day])
