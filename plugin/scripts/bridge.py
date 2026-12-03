#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12"
# dependencies = ["questdb==6.1.0", "pyarrow==26.0.1", "numpy==2.5.5"]
# ///
"""Run QuestDB in parallel with kdb+: subscribe to the tickerplant as an RDB
does and write every update to the migrated QuestDB tables over QWP.

From KX's documentation of the tickerplant (code.kx.com/q/architecture/uq,
tickq, rq): a subscriber calls .u.sub[table;syms] synchronously and gets
(table; empty schema table); the tickerplant then calls upd[table;data]
asynchronously with each update, data a table whose `time` column is the
time of day of .u.d, the tickerplant's current date; at end of day it calls
.u.end[date] with the date that ended.

Each update is converted with the manifest's rules (the same as the load,
so live rows equal what a later load of that day would give: time of day
plus .u.d for the designated timestamp, units, symbols) and sent row by row
with a QWP sender into the table the load created.

The bridge is a subscriber like any other: the tickerplant serves it as it
serves the RDB, and nothing else on the kdb+ side changes. It holds no log:
rows published while it is down are not in QuestDB. On start it says so
when its state file shows an unfinished day; the skill describes the refill.

Usage:
  uv run bridge.py --tp tphost:5010 --manifest manifest.json [--tables trade,quote]
       [--syms AAPL,IBM] [--prefix ""] [--state bridge_state.json] [--host H]
       [--max-seconds N]
Credentials for kdb+: KDB_USER, KDB_PASSWORD; tcps:// for TLS (see capture.py).
"""
import argparse
import datetime as dt
import json
import signal
import sys
import time
from pathlib import Path

import pyarrow as pa
import pyarrow.compute as pc
from questdb import TimestampNanos

sys.path.insert(0, str(Path(__file__).resolve().parent))
from capture import kdb_address, to_arrow  # noqa: E402
from kdbmig import journal  # noqa: E402
from kdbmig.qipc import QAtom, QTable, QVector, connect  # noqa: E402
from kdbmig.qwp import connect as qdb_connect  # noqa: E402
from replay import designated_ns, to_python  # noqa: E402

UNIT_NS = {"s": 10**9, "ms": 10**6, "us": 10**3, "ns": 1}


def q_date(atom) -> str:
    return (dt.date(2000, 1, 1) + dt.timedelta(days=int(atom.value))).isoformat()


def as_planned(arr: pa.Array, planned: str) -> pa.Array:
    """The column in the Arrow type the plan was made from, so the manifest's
    units apply (q time arrives as time32[ms]; an on-host CSV export staged
    it as duration[ns])."""
    if str(arr.type) == planned:
        return arr
    src, dst = arr.type, planned
    if pa.types.is_list(src) and dst.startswith("list<"):  # list<item: T> and list<element: T> are the same
        if str(src.value_type) == dst.split(":", 1)[1].rstrip(">").strip():
            return arr
    temporal = (pa.types.is_time(src) or pa.types.is_duration(src) or pa.types.is_timestamp(src))
    if temporal and ("time" in dst or "duration" in dst or "timestamp" in dst):
        sunit = src.unit
        dunit = dst[dst.index("[") + 1:dst.index("]")].split(",")[0].strip()
        ints = arr.cast(pa.int32() if pa.types.is_time32(src) else pa.int64()).cast(pa.int64())
        scaled = pc.divide(pc.multiply(ints, UNIT_NS[sunit]), UNIT_NS[dunit])
        kind = dst.split("[")[0]
        target = {"time32": pa.time32, "time64": pa.time64, "duration": pa.duration,
                  "timestamp": pa.timestamp}[kind](dunit)
        return scaled.cast(pa.int32() if kind == "time32" else pa.int64()).cast(target)
    if dst.startswith("dictionary"):
        return arr.dictionary_encode() if not pa.types.is_dictionary(src) else arr
    try:
        return arr.cast(pa.type_for_alias(dst))
    except (ValueError, pa.ArrowInvalid, pa.ArrowNotImplementedError, KeyError) as e:
        raise ValueError(f"column of type {src} cannot become the planned {dst}: {e}") from None


class Bridge:
    def __init__(self, a):
        self.a = a
        m = json.loads(a.manifest.read_text())
        self.plans = m["tables"]
        self.state_path = a.state
        self.state = {"date": None, "tables": {}, "clean_stop": False}
        self.stop = False

    def start(self, kdb):
        d = kdb.query(".u.d")
        if not isinstance(d, QAtom) or d.t != "d":
            sys.exit(f"bridge: .u.d is {d!r}, not a date: is {self.a.tp} a tickerplant?")
        self.date = q_date(d)
        prev = json.loads(self.state_path.read_text()) if self.state_path.exists() else None
        if prev and prev.get("date") == self.date and not prev.get("clean_stop"):
            last = {t: s.get("last_ts") for t, s in prev["tables"].items()}
            msg = (f"the previous run on {self.date} did not stop cleanly; updates published after {last} "
                   f"and before now are not in QuestDB (refill: see the replay skill)")
            print("WARNING", msg, flush=True)
            journal.record("bridge", "gap in the live feed", subject="migration:bridge", note=msg, status="gap")
        wanted = self.a.tables.split(",") if self.a.tables else list(self.plans)
        syms = "`" + "`".join(self.a.syms.split(",")) if self.a.syms else "`"
        self.tables = {}
        for t in wanted:
            if t not in self.plans or self.plans[t].get("skip"):
                sys.exit(f"bridge: {t} is not a planned table in the manifest")
            if any(c.get("synthetic") and c["name"] == self.plans[t]["designated"]
                   for c in self.plans[t]["columns"]):
                sys.exit(f"bridge: {t} has no time column of its own (its as_of was added at load): "
                         f"reference data, not a tickerplant table")
            r = kdb.query(f".u.sub[`{t};{syms}]")
            if not (isinstance(r, list) and len(r) == 2 and isinstance(r[1], QTable)):
                sys.exit(f"bridge: .u.sub[`{t};...] returned {type(r).__name__}, not (table; schema)")
            cols = r[1].columns
            plan = {c["name"]: c for c in self.plans[t]["columns"]}
            missing = [c for c in plan if c not in cols]
            if missing:
                sys.exit(f"bridge: {t} in the tickerplant has no {missing}; the manifest expects them")
            extra = [c for c in cols if c not in plan]
            self.tables[t] = {"plan": self.plans[t], "extra": extra}
            self.state["tables"].setdefault(t, {"messages": 0, "rows": 0, "last_ts": None})
            if extra:
                print(f"{t}: columns not in the manifest, not written: {extra}", flush=True)
            if self.plans[t].get("partition_by") not in ("DAY", "HOUR"):
                msg = (f"{t} is PARTITION BY {self.plans[t].get('partition_by')}: a refill after an outage "
                       f"drops and reloads one day, which needs DAY or HOUR (assess --live {t})")
                print("WARNING", msg, flush=True)
                journal.record("bridge", "table cannot be refilled by day", subject=f"table:{t}", note=msg,
                               status="warning")
        self.state["date"] = self.date
        print(f"bridge: subscribed to {list(self.tables)} on {self.a.tp}, date {self.date}", flush=True)
        journal.record("bridge", "subscribe to the tickerplant", subject="migration:bridge",
                       input={"tickerplant": self.a.tp, "tables": list(self.tables), "syms": self.a.syms or "all",
                              "date": self.date},
                       note="QuestDB now receives every update the RDB receives", status="running")

    def batch(self, sender, t, data):
        info = self.tables.get(t)
        if info is None:
            return
        plan = info["plan"]
        if isinstance(data, QTable):
            names, cols = data.columns, data.data
        elif isinstance(data, list):  # a list of columns, in schema order
            names, cols = [c["name"] for c in plan["columns"]], data
        else:
            return
        by = dict(zip(names, cols))
        raw = {}
        for c in plan["columns"]:
            arr = to_arrow(by[c["name"]], c["q"])
            raw[c["name"]] = as_planned(arr, c["arrow"])
        tbl = pa.table(raw)
        if tbl.num_rows == 0:
            return
        dcol = next(c for c in plan["columns"] if c["name"] == plan["designated"])
        ts = designated_ns(tbl, dcol, self.date).to_pylist()
        values = {c["name"]: to_python(tbl.column(c["name"]), c, self.date)
                  for c in plan["columns"] if c["name"] != dcol["name"]}
        kinds = {c["name"]: c["target"] for c in plan["columns"]}
        name = self.a.prefix + t
        for i, tsv in enumerate(ts):
            syms, vals = {}, {}
            for n, v in values.items():
                if v[i] is None:
                    continue
                (syms if kinds[n] == "SYMBOL" else vals)[n] = v[i]
            sender.row(name, symbols=syms, columns=vals, at=TimestampNanos(tsv))
        sender.flush()
        s = self.state["tables"][t]
        s["messages"] += 1
        s["rows"] += tbl.num_rows
        s["last_ts"] = dt.datetime.fromtimestamp(ts[-1] / 1e9, dt.timezone.utc).isoformat()

    def save(self):
        self.state_path.write_text(json.dumps(self.state, indent=1) + "\n")

    def run(self):
        signal.signal(signal.SIGTERM, lambda *_: setattr(self, "stop", True))
        signal.signal(signal.SIGINT, lambda *_: setattr(self, "stop", True))
        t0, saved = time.monotonic(), time.monotonic()
        with connect(self.a.tp) as kdb, qdb_connect(self.a.host) as db, db.sender() as sender:
            self.start(kdb)
            self.save()
            while not self.stop:
                if self.a.max_seconds and time.monotonic() - t0 > self.a.max_seconds:
                    break
                got = kdb.receive(wait=0.5)
                if got is not None:
                    _, m = got
                    if isinstance(m, list) and m and isinstance(m[0], (QAtom, QVector)):
                        fn = m[0].value if isinstance(m[0], QAtom) else m[0].data
                        if fn == "upd" and len(m) == 3 and isinstance(m[1], QAtom):
                            self.batch(sender, m[1].value, m[2])
                        elif fn == ".u.end" and len(m) == 2 and isinstance(m[1], QAtom):
                            ended = q_date(m[1])
                            self.date = (dt.date.fromisoformat(ended) + dt.timedelta(days=1)).isoformat()
                            self.state["date"] = self.date
                            print(f"bridge: end of day {ended}; now {self.date}", flush=True)
                            journal.record("bridge", "end of day", subject="migration:bridge",
                                           input=ended, note="nothing to do in QuestDB: partitions roll by "
                                           "timestamp", status="running")
                if time.monotonic() - saved > 5:
                    self.save()
                    saved = time.monotonic()
            sender.flush(wait=True)
        self.state["clean_stop"] = True
        self.save()
        totals = {t: {k: s[k] for k in ("messages", "rows")} for t, s in self.state["tables"].items()}
        print(f"bridge: stopped; {totals}", flush=True)
        journal.record("bridge", "stop", subject="migration:bridge", evidence=totals, status="stopped cleanly")


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--tp", required=True, type=kdb_address, help="tickerplant host:port (tcps:// for TLS)")
    p.add_argument("--manifest", type=Path, required=True)
    p.add_argument("--tables", help="default: every table of the manifest")
    p.add_argument("--syms", help="subscribe to these syms only (default all)")
    p.add_argument("--prefix", default="", help="write to <prefix><table> instead of the loaded table")
    p.add_argument("--state", type=Path, default=Path("bridge_state.json"))
    p.add_argument("--host", help="QuestDB: host:port or connect string")
    p.add_argument("--max-seconds", type=float, help="stop after this long (tests)")
    Bridge(p.parse_args()).run()


if __name__ == "__main__":
    main()
