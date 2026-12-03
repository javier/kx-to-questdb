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
serves the RDB, and nothing else on the kdb+ side changes. It holds no log,
and a subscriber only receives what is published after it subscribes.

Starting with today under way (or again after it stopped), it first reads
the newest row QuestDB holds for today, which is where it really stopped.
With --catch-up-from an RDB (any process holding today's tables), it then
subscribes and fetches from the RDB the rows newer than that, and skips
live rows the catch-up already wrote: no gap and no duplicates. Rows are
compared by their designated timestamp; a tickerplant stamps each message
with one time, so this assumes two messages of a table never share a
timestamp, and that each message is committed whole (one flush each).
Without a catch-up source it records what QuestDB lacks instead.

bridge_state.json keeps, per day and table, where QuestDB is complete from
and the gaps (`coverage`), which `shadow.py --bridge-state` uses to compare
only covered windows; the day's counters (cumulative across restarts); and
the process id. It is written after each update (at most once a second).

Usage:
  uv run bridge.py --tp tphost:5010 --manifest manifest.json [--tables trade,quote]
       [--syms AAPL,IBM] [--catch-up-from rdbhost:5011] [--prefix ""]
       [--state bridge_state.json] [--host H] [--max-seconds N]
Credentials for kdb+: KDB_USER, KDB_PASSWORD; tcps:// for TLS (see capture.py).
"""
import argparse
import datetime as dt
import json
import os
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
from kdbmig.qdb import ident  # noqa: E402
from kdbmig.qipc import QAtom, QTable, QVector, connect  # noqa: E402
from kdbmig.qwp import connect as qdb_connect  # noqa: E402
from replay import designated_ns, to_python  # noqa: E402

DAY_NS = 86_400 * 10**9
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


def day_start_ns(date: str) -> int:
    return (dt.date.fromisoformat(date) - dt.date(1970, 1, 1)).days * DAY_NS


def iso(ns: int) -> str:
    return dt.datetime.fromtimestamp(ns // 10**9, dt.timezone.utc).replace(
        microsecond=(ns % 10**9) // 1000).isoformat()


def q_literal(ns: int, date: str, qtype: str) -> str:
    """A time for a q where clause: the time of day of `date` for a timespan
    column (tickerplant and RDB tables), else a q timestamp."""
    if qtype == "n":
        tod = ns - day_start_ns(date)
        s, frac = divmod(tod, 10**9)
        return f"0D{s // 3600:02d}:{s // 60 % 60:02d}:{s % 60:02d}.{frac:09d}"
    t = dt.datetime.fromtimestamp(ns // 10**9, dt.timezone.utc)
    return f"{t:%Y.%m.%dD%H:%M:%S}.{ns % 10**9:09d}"


class Bridge:
    def __init__(self, a):
        self.a = a
        m = json.loads(a.manifest.read_text())
        self.plans = m["tables"]
        self.state_path = a.state
        self.state = {"date": None, "pid": os.getpid(), "clean_stop": False, "tables": {}, "coverage": {}}
        self.stop = False
        self.cut = {}       # table -> ns: rows at or before it are in QuestDB already (catch-up, earlier run)
        self.pending = {}   # table -> gap start (ns or None) waiting for the first live row
        self.last_save = 0.0

    def qdb_max(self, db, t):
        """The newest row QuestDB holds for today, in ns: where an earlier run really
        stopped (the state file can lag the writes)."""
        name, d = self.a.prefix + t, self.plans[t]["designated"]
        try:
            db.query(f"SELECT wait_wal_table('{name}')").to_arrow()
            r = db.query(f"SELECT max({ident(d)}) m FROM {ident(name)} WHERE {ident(d)} IN '{self.date}'").to_arrow()
        except Exception:  # noqa: BLE001 - no table yet (a --prefix target): nothing written
            return None
        if r.num_rows == 0:  # no row today: QWP returns no row for an aggregate over nothing
            return None
        return r.column("m").cast(pa.int64())[0].as_py()

    def coverage(self, t):
        return self.state["coverage"].setdefault(self.date, {}).setdefault(t, {"complete_from": None, "gaps": []})

    def start(self, kdb, db, src, sender):
        d = kdb.query(".u.d")
        if not isinstance(d, QAtom) or d.t != "d":
            sys.exit(f"bridge: .u.d is {d!r}, not a date: is {self.a.tp} a tickerplant?")
        self.date = q_date(d)
        prev = json.loads(self.state_path.read_text()) if self.state_path.exists() else None
        if prev and prev.get("date") == self.date:
            # same day: keep the day's counters and what is known about coverage
            self.state["tables"] = prev.get("tables", {})
            self.state["coverage"] = prev.get("coverage", {})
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
            # subscribe first: from here every update reaches this connection, so the
            # catch-up below only has to cover what came before
            r = kdb.query(f".u.sub[`{t};{syms}]")
            if not (isinstance(r, list) and len(r) == 2 and isinstance(r[1], QTable)):
                sys.exit(f"bridge: .u.sub[`{t};...] returned {type(r).__name__}, not (table; schema)")
            cols = r[1].columns
            plan = {c["name"]: c for c in self.plans[t]["columns"] if not c.get("synthetic")}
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
                              "date": self.date, "catch_up_from": self.a.catch_up_from},
                       note="QuestDB now receives every update the RDB receives", status="running")
        for t in self.tables:
            had = self.qdb_max(db, t)
            cov = self.coverage(t)
            known = cov["complete_from"] is not None
            if src is not None:
                dcol = next(c for c in self.plans[t]["columns"] if c["name"] == self.plans[t]["designated"])
                where = "" if had is None else f" where {dcol['name']} > {q_literal(had, self.date, dcol['q'])}"
                if self.a.syms:
                    where += (" and " if where else " where ") + f"sym in {syms}"
                rows = src.query(f"select from {t}{where}")
                n, top = self.batch(sender, t, rows, live=False) if isinstance(rows, QTable) else (0, None)
                sender.flush(wait=True)
                self.cut[t] = max(x for x in (had, top, -1) if x is not None)
                if not known:
                    cov["complete_from"] = iso(day_start_ns(self.date))
                msg = (f"{t}: caught up {n:,} rows of {self.date} from {self.a.catch_up_from}"
                       + (f" after {iso(had)}" if had is not None else "") + "; no gap")
                print(msg, flush=True)
                journal.record("bridge", "catch up today's earlier rows", subject=f"table:{t}",
                               input={"from": self.a.catch_up_from, "after": iso(had) if had is not None else None},
                               evidence={"rows": n}, note=msg, status="caught up")
            else:
                self.cut[t] = had if had is not None else -1
                self.pending[t] = had
                if known:  # a run earlier today: whatever was published since it stopped is missing
                    msg = (f"{t}: QuestDB has {self.date} up to {iso(had) if had is not None else 'nothing'}; "
                           f"rows published after that until this restart are missing (start with "
                           f"--catch-up-from an RDB to include them, or refill the day from the HDB)")
                    print("WARNING", msg, flush=True)
                    journal.record("bridge", "gap in the live feed", subject=f"table:{t}", note=msg, status="gap")
        self.save(force=True)

    def first_live_row(self, t, ns):
        """Without a catch-up, the first live row fixes what QuestDB lacks for today."""
        gap_from = self.pending.pop(t)
        cov = self.coverage(t)
        if cov["complete_from"] is None:
            # nothing known about today: QuestDB is complete from this row on (rows it may
            # hold from before, such as a load, are not counted on)
            cov["complete_from"] = iso(ns)
            msg = (f"{t}: QuestDB is complete for {self.date} from {iso(ns)} on; rows published before the "
                   f"bridge started are not in it (start with --catch-up-from an RDB to include them, or "
                   f"refill the day from the HDB after end of day)")
        else:
            start = gap_from if gap_from is not None else day_start_ns(self.date)
            cov["gaps"].append([iso(start), iso(ns)])
            msg = (f"{t}: rows published after {iso(start)} and before {iso(ns)} are not in QuestDB "
                   f"(the bridge was not running)")
        print("WARNING", msg, flush=True)
        journal.record("bridge", "gap in the live feed", subject=f"table:{t}", note=msg, status="gap")

    def batch(self, sender, t, data, live=True):
        """Write one update (or a catch-up result); returns (rows written, newest ns)."""
        info = self.tables.get(t)
        if info is None:
            return 0, None
        plan = info["plan"]
        cols_plan = [c for c in plan["columns"] if not c.get("synthetic")]
        if isinstance(data, QTable):
            names, cols = data.columns, data.data
        elif isinstance(data, list):  # a list of columns, in schema order
            names, cols = [c["name"] for c in cols_plan], data
        else:
            return 0, None
        by = dict(zip(names, cols))
        raw = {}
        for c in cols_plan:
            arr = to_arrow(by[c["name"]], c["q"])
            raw[c["name"]] = as_planned(arr, c["arrow"])
        tbl = pa.table(raw)
        if tbl.num_rows == 0:
            return 0, None
        dcol = next(c for c in cols_plan if c["name"] == plan["designated"])
        ts = designated_ns(tbl, dcol, self.date).to_pylist()
        cut = self.cut.get(t, -1)
        keep = [i for i, v in enumerate(ts) if v > cut]  # already written by the catch-up or a run before
        if not keep:
            return 0, None
        if live and t in self.pending:
            self.first_live_row(t, ts[keep[0]])
        values = {c["name"]: to_python(tbl.column(c["name"]), c, self.date)
                  for c in cols_plan if c["name"] != dcol["name"]}
        kinds = {c["name"]: c["target"] for c in cols_plan}
        name = self.a.prefix + t
        for i in keep:
            syms, vals = {}, {}
            for n, v in values.items():
                if v[i] is None:
                    continue
                (syms if kinds[n] == "SYMBOL" else vals)[n] = v[i]
            sender.row(name, symbols=syms, columns=vals, at=TimestampNanos(ts[i]))
        sender.flush()  # one tickerplant message, one frame
        s = self.state["tables"][t]
        s["messages"] += 1
        s["rows"] += len(keep)
        s["last_ts"] = iso(ts[keep[-1]])
        self.save()
        return len(keep), ts[keep[-1]]

    def save(self, force=False):
        if force or time.monotonic() - self.last_save >= 1:
            tmp = self.state_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.state, indent=1) + "\n")
            tmp.replace(self.state_path)
            self.last_save = time.monotonic()

    def run(self):
        signal.signal(signal.SIGTERM, lambda *_: setattr(self, "stop", True))
        signal.signal(signal.SIGINT, lambda *_: setattr(self, "stop", True))
        t0 = time.monotonic()
        src = connect(self.a.catch_up_from) if self.a.catch_up_from else None
        try:
            with connect(self.a.tp) as kdb, qdb_connect(self.a.host) as db, db.sender() as sender:
                self.start(kdb, db, src, sender)
                if src is not None:
                    src.close()
                    src = None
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
                                for t in self.tables:  # running across midnight: the new day is whole
                                    self.coverage(t)["complete_from"] = iso(day_start_ns(self.date))
                                    self.pending.pop(t, None)
                                self.save(force=True)
                                print(f"bridge: end of day {ended}; now {self.date}", flush=True)
                                journal.record("bridge", "end of day", subject="migration:bridge",
                                               input=ended, note="nothing to do in QuestDB: partitions roll by "
                                               "timestamp", status="running")
                sender.flush(wait=True)
        finally:
            if src is not None:
                src.close()
        self.state["clean_stop"] = True
        self.save(force=True)
        totals = {t: {k: s[k] for k in ("messages", "rows")} for t, s in self.state["tables"].items()}
        print(f"bridge: stopped; {totals}", flush=True)
        journal.record("bridge", "stop", subject="migration:bridge", evidence=totals, status="stopped cleanly")


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--tp", required=True, type=kdb_address, help="tickerplant host:port (tcps:// for TLS)")
    p.add_argument("--manifest", type=Path, required=True)
    p.add_argument("--tables", help="default: every table of the manifest")
    p.add_argument("--syms", help="subscribe to these syms only (default all)")
    p.add_argument("--catch-up-from", type=kdb_address,
                   help="an RDB (or any process with today's tables) to fetch today's earlier rows from")
    p.add_argument("--prefix", default="", help="write to <prefix><table> instead of the loaded table")
    p.add_argument("--state", type=Path, default=Path("bridge_state.json"))
    p.add_argument("--host", help="QuestDB: host:port or connect string")
    p.add_argument("--max-seconds", type=float, help="stop after this long (tests)")
    Bridge(p.parse_args()).run()


if __name__ == "__main__":
    main()
