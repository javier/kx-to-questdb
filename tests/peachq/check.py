#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12"
# dependencies = ["numpy==2.5.5"]
# ///
"""Helpers for tests/peachq/run.sh.

  check.py wait HOST:PORT [SECONDS]       until a q process accepts logins
  check.py tp HOST:PORT pause|go|eod      control the estate's tickerplant
  check.py snapshot HOST:PORT OUT.json    the tickerplant's day: .u.d, rows and
                                          a column sum per table
  check.py compare SNAPSHOT.json QDB      QuestDB holds the same rows for that day
  check.py restored HOST:PORT             after the listener: the access handler
                                          is back (alice's free-form q refused)
"""
import datetime as dt
import json
import socket
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "plugin" / "scripts"))
from kdbmig.qdb import exec_sql  # noqa: E402
from kdbmig.qipc import Connection, QError  # noqa: E402

SUMS = {"pq_trade": "size", "pq_quote": "bsize"}


def addr(s):
    h, p = s.rsplit(":", 1)
    return h, int(p)


def main(a):
    if a[0] == "wait":
        h, p = addr(a[1])
        end = time.time() + float(a[2] if len(a) > 2 else 20)
        while time.time() < end:
            try:
                socket.create_connection((h, p), timeout=1).close()
                return
            except OSError:
                time.sleep(0.2)
        sys.exit(f"nothing listening on {a[1]}")
    if a[0] == "tp":
        with Connection(*addr(a[1])) as c:
            r = c.query(f".u.{a[2]}[]")
            ended = dt.date(2000, 1, 1) + dt.timedelta(days=int(r.value)) if a[2] == "eod" else None
            print(f"tp {a[2]}" + (f": {ended} ended" if ended else ""))
        return
    if a[0] == "snapshot":
        with Connection(*addr(a[1])) as c:
            day = c.query("string .u.d").data.replace(".", "-")
            out = {"day": day, "tables": {}}
            for t, col in SUMS.items():
                out["tables"][t] = {"rows": c.query(f"count {t}").value,
                                    "sum": int(c.query(f"sum {t}`{col}").value)}
        Path(a[2]).write_text(json.dumps(out) + "\n")
        print(f"snapshot {out}")
        return
    if a[0] == "compare":
        snap = json.loads(Path(a[1]).read_text())
        bad = []
        for t, want in snap["tables"].items():
            got = exec_sql(a[2], f"SELECT count() n, sum({SUMS[t]}) s FROM {t} WHERE time IN '{snap['day']}'")["dataset"][0]
            ok = got[0] == want["rows"] and int(got[1] or 0) == want["sum"]
            print(f"{t} {snap['day']}: tickerplant {want['rows']} rows, QuestDB {got[0]} {'OK' if ok else 'DIFFERENT'}")
            bad += [] if ok else [t]
        sys.exit(1 if bad else 0)
    if a[0] == "restored":
        h, p = addr(a[1])
        with Connection(h, p, user="admin", password="test-only-admin") as c:
            if "use the .api functions" not in c.query("string .z.pg").data:
                sys.exit("the access handler .z.pg is not the estate's after the listener stopped")
        try:
            with Connection(h, p, user="alice", password="test-only-alice") as c:
                c.query("count pq_trade")
            sys.exit("alice ran free-form q after the listener stopped: the access handler is gone")
        except QError as e:
            print(f"access handler restored: alice refused ({e})")
        return
    sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
