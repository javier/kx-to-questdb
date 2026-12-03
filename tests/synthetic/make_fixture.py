#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12"
# dependencies = ["pyarrow==26.0.1"]
# ///
"""Generate a small synthetic kdb+ export that is deliberately NOT TAQ, to
test the generic scripts: every q type, SQL keywords as column names, nulls,
several partition dates, a sym-sorted (parted) table, a plain reference table,
a q CSV export, and `meta` outputs in both q console and CSV form.

Also writes q-style reference outputs (as `save` would write them) for a few
q queries, computed here in Python, and the query inventory.

Layout under OUT:
  export/fx/date=2026-07-0[1-3]/part-0.parquet   timespan time + date, p#sym order
  export/orders/date=2026-07-0[1-2]/part-0.parquet  q timestamp, all types
  export/instruments.parquet                    no temporal column
  export/ticks.csv                              q CSV text, one day, no date column
  meta/*.txt, meta/orders.csv                   `meta` outputs
  queries.jsonl, params.json, reference/<id>.csv

Usage: uv run make_fixture.py OUT [--rows 20000]
"""
import argparse
import csv
import datetime as dt
import json
import random
import uuid
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

DATES = [dt.date(2026, 7, 1), dt.date(2026, 7, 2), dt.date(2026, 7, 3)]
SYMS = ["EURUSD", "GBPUSD", "USDJPY", "AUDUSD", "USDCHF"]
VENUES = ["EBS", "LMAX", "HOTSPOT", "CURRENEX"]
NS = 10**9


def q_span(ns):
    if ns is None:
        return ""
    neg = "-" if ns < 0 else ""
    ns = abs(ns)
    d, r = divmod(ns, 86_400 * NS)
    h, r = divmod(r, 3600 * NS)
    m, r = divmod(r, 60 * NS)
    s, f = divmod(r, NS)
    return f"{neg}{d}D{h:02}:{m:02}:{s:02}.{f:09}"


def q_ts(date, ns):
    return f"{date:%Y.%m.%d}D" + q_span(ns)[2:]


def q_date(d):
    return "" if d is None else f"{d:%Y.%m.%d}"


def q_float(x):
    if x is None or x != x:
        return ""
    r = repr(float(x))
    return r[:-2] if r.endswith(".0") else r


def write_csv(path, header, rows):
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("out", type=Path)
    p.add_argument("--rows", type=int, default=20000)
    a = p.parse_args()
    rnd = random.Random(42)
    out = a.out
    exp, meta, ref = out / "export", out / "meta", out / "reference"
    for d in (exp, meta, ref):
        d.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------ fx
    # HDB table: date partitions, time is a timespan, rows sorted sym then time
    # (p#sym), with timestamp ties inside a sym.
    fx_rows = {}
    for date in DATES:
        rows = []
        for sym in sorted(SYMS):  # parted (p#) partition, sorted by sym as HDBs usually are
            t = 8 * 3600 * NS
            px = 1.0 + SYMS.index(sym) * 0.25
            for _ in range(a.rows // len(SYMS)):
                t += rnd.choice([0, 0, 1, 1000, 250_000_000, 3 * NS])
                px += rnd.choice([-1, 0, 1]) * 0.0001
                bid = round(px, 5)
                ask = round(px + 0.0002, 5)
                bsize = rnd.choice([0, 1, 2, 5, 10]) * 1_000_000
                asize = rnd.choice([0, 1, 2, 5, 10]) * 1_000_000
                src = rnd.choice(["A", "B", " "])
                latency = None if rnd.random() < 0.05 else rnd.choice([1, 50_000, 2 * 86_400 * NS])
                rows.append((t, sym, bid, ask, bsize, asize, src, latency, rnd.random() < 0.5))
        fx_rows[date] = rows
        cols = list(zip(*rows))
        tbl = pa.table({
            "time": pa.array(cols[0], pa.duration("ns")),
            "sym": pa.array(cols[1]).dictionary_encode(),
            "bid": pa.array(cols[2], pa.float64()),
            "ask": pa.array(cols[3], pa.float64()),
            "bsize": pa.array(cols[4], pa.int64()),
            "asize": pa.array(cols[5], pa.int64()),
            "src": pa.array(cols[6], pa.string()),
            "latency": pa.array(cols[7], pa.duration("ns")),
            "active": pa.array(cols[8], pa.bool_()),
        })
        d = exp / "fx" / f"date={date}"
        d.mkdir(parents=True, exist_ok=True)
        pq.write_table(tbl, d / "part-0.parquet")
    (meta / "fx.txt").write_text(
        "c      | t f a\n"
        "-------| -----\n"
        "date   | d\n"
        "time   | n\n"
        "sym    | s   p\n"
        "bid    | f\n"
        "ask    | f\n"
        "bsize  | j\n"
        "asize  | j\n"
        "src    | c\n"
        "latency| n\n"
        "active | b\n")

    # -------------------------------------------------------------- orders
    # q timestamp column, keyword column names, every scalar q type, nulls,
    # unsigned byte, guid as 16 bytes, integer and float lists.
    order_rows = {}
    oid = 0
    for date in DATES[:2]:
        rows = []
        base = (date - dt.date(1970, 1, 1)).days * 86_400 * NS
        ts = base + 9 * 3600 * NS
        for _ in range(a.rows // 2):
            ts += rnd.choice([0, 1, 1_000_000, 2 * NS])
            oid += 1
            rows.append({
                "ts": ts,
                "id": uuid.UUID(int=rnd.getrandbits(128)).bytes,
                "order": oid,
                "offset": None if rnd.random() < 0.1 else rnd.randint(-5, 300),
                "sample": rnd.choice([None, 0.1, 1.5, 2.25, 1e6 + 0.3]),
                "qty": None if rnd.random() < 0.05 else rnd.randint(1, 10**9),
                "px": rnd.choice([float("nan"), 99.5, 100.25, 101.0]),
                "side": rnd.choice(["B", "S"]),
                "venue": rnd.choice(VENUES),
                "comment": f"note {oid} {rnd.getrandbits(32):08x}",
                "flags": rnd.randint(0, 255),
                "mon": rnd.randint(300, 320),
                "settle": date + dt.timedelta(days=2),
                "cutoff": rnd.randint(0, 86_399_999),
                "minute": rnd.randint(0, 1439),
                "second": rnd.randint(0, 86399),
                "levels": [rnd.randint(1, 9) for _ in range(rnd.randint(0, 3))],
                "weights": [round(rnd.random(), 3) for _ in range(2)],
                "fill": rnd.random() < 0.3,
            })
        order_rows[date] = rows
        tbl = pa.table({
            "ts": pa.array([r["ts"] for r in rows], pa.timestamp("ns")),
            "id": pa.array([r["id"] for r in rows], pa.binary(16)),
            "order": pa.array([r["order"] for r in rows], pa.int64()),
            "offset": pa.array([r["offset"] for r in rows], pa.int16()),
            "sample": pa.array([r["sample"] for r in rows], pa.float32()),
            "qty": pa.array([r["qty"] for r in rows], pa.int64()),
            "px": pa.array([r["px"] for r in rows], pa.float64()),
            "side": pa.array([r["side"] for r in rows], pa.string()),
            "venue": pa.array([r["venue"] for r in rows]).dictionary_encode(),
            "comment": pa.array([r["comment"] for r in rows], pa.string()),
            "flags": pa.array([r["flags"] for r in rows], pa.uint8()),
            "mon": pa.array([r["mon"] for r in rows], pa.int32()),
            "settle": pa.array([r["settle"] for r in rows], pa.date32()),
            "cutoff": pa.array([r["cutoff"] for r in rows], pa.time32("ms")),
            "minute": pa.array([r["minute"] for r in rows], pa.int32()),
            "second": pa.array([r["second"] for r in rows], pa.int32()),
            "levels": pa.array([r["levels"] for r in rows], pa.list_(pa.int64())),
            "weights": pa.array([r["weights"] for r in rows], pa.list_(pa.float64())),
            "fill": pa.array([r["fill"] for r in rows], pa.bool_()),
        })
        d = exp / "orders" / f"date={date}"
        d.mkdir(parents=True, exist_ok=True)
        pq.write_table(tbl, d / "part-0.parquet")
    write_csv(meta / "orders.csv", ["c", "t", "f", "a"], [
        ["date", "d", "", ""], ["ts", "p", "", ""], ["id", "g", "", ""], ["order", "j", "", ""],
        ["offset", "h", "", ""], ["sample", "e", "", ""], ["qty", "j", "", ""], ["px", "f", "", ""],
        ["side", "c", "", ""], ["venue", "s", "", "g"], ["comment", "C", "", ""],
        ["flags", "x", "", ""], ["mon", "m", "", ""], ["settle", "d", "", ""],
        ["cutoff", "t", "", ""], ["minute", "u", "", ""], ["second", "v", "", ""],
        ["levels", "J", "", ""], ["weights", "F", "", ""], ["fill", "b", "", ""]])

    # --------------------------------------------------------- instruments
    inst = [("EURUSD", "Euro / US Dollar", 100000, 0.00001, dt.date(1999, 1, 4)),
            ("GBPUSD", "Sterling / US Dollar", 100000, 0.00001, None),
            ("USDJPY", "US Dollar / Yen", 100000, 0.001, dt.date(1999, 1, 4)),
            ("AUDUSD", "Aussie / US Dollar", 100000, 0.00001, dt.date(2001, 5, 1))]
    cols = list(zip(*inst))
    pq.write_table(pa.table({
        "sym": pa.array(cols[0]), "name": pa.array(cols[1]),
        "lot": pa.array(cols[2], pa.int32()), "tick": pa.array(cols[3], pa.float64()),
        "listed": pa.array(cols[4], pa.date32())}), exp / "instruments.parquet")
    (meta / "instruments.txt").write_text(
        "c     | t f a\n------| -----\nsym   | s   u\nname  | C\nlot   | i\ntick  | f\nlisted| d\n")

    # --------------------------------------------------------------- ticks
    # q CSV text as `save` writes it: a single in-memory table, time of day as
    # q time (t), no date column. No meta: types are inferred from the text.
    ticks = []
    t = 9 * 3600 * 1000
    for i in range(2000):
        t += rnd.choice([0, 1, 5, 100])
        ticks.append((f"{t // 3600000:02}:{t // 60000 % 60:02}:{t // 1000 % 60:02}.{t % 1000:03}",
                      rnd.choice(SYMS), q_float(round(rnd.uniform(1, 2), 4)),
                      str(rnd.randint(1, 50) * 100) if rnd.random() > 0.02 else "",
                      rnd.choice(["1", "0"])))
    write_csv(exp / "ticks.csv", ["time", "sym", "price", "size", "buy"], ticks)

    # --------------------------------------------------- queries and refs
    queries = []

    def add(qid, q, header, rows, ordered=True, desc="", float_rel=None):
        rec = {"id": qid, "q": q, "ordered": ordered, "description": desc}
        if float_rel:
            rec["float_rel"] = float_rel
        queries.append(rec)
        write_csv(ref / f"{qid}.csv", header, rows)

    d2 = DATES[1]
    # 1: plain select on an HDB date, one sym: q adds the virtual date column
    #    first and returns rows in table order (time order within the sym)
    sel = [r for r in fx_rows[d2] if r[1] == "GBPUSD"]
    add("fx_sym_day", "select from fx where date=2026.07.02, sym=`GBPUSD",
        ["date", "time", "sym", "bid", "ask", "bsize", "asize", "src", "latency", "active"],
        [[q_date(d2), q_span(r[0]), r[1], q_float(r[2]), q_float(r[3]), r[4], r[5],
          r[6], q_span(r[7]), int(r[8])] for r in sel],
        desc="HDB select: virtual date column, char null as space, timespan durations")
    # 2: whole table on two dates: p#sym order is sym-major within each date
    sel = [(d, r) for d in DATES[:2] for r in fx_rows[d] if r[0] < 8 * 3600 * NS + 2 * NS]
    add("fx_early", "select date, time, sym, bid from fx where date within 2026.07.01 2026.07.02, time<0D08:00:02",
        ["date", "time", "sym", "bid"],
        [[q_date(d), q_span(r[0]), r[1], q_float(r[2])] for d, r in sel],
        desc="multi-date select over a parted table: date, then sym, then time order")
    # 3: keyed aggregate, sorted by key
    agg = {}
    for d in DATES:
        for r in fx_rows[d]:
            s = agg.setdefault(r[1], [0, 0.0, -1e300, 0])
            s[0] += 1
            s[1] += (r[3] - r[2])
            s[2] = max(s[2], r[3])
    add("fx_spread_by_sym", "select n:count i, avgSpread:avg ask-bid, maxAsk:max ask by sym from fx",
        ["sym", "n", "avgSpread", "maxAsk"],
        [[s, v[0], q_float(v[1] / v[0]), q_float(v[2])] for s, v in sorted(agg.items())],
        desc="keyed aggregate over all dates")
    # 4: real sum by a short keyword column, nulls form their own group (first)
    g = {}
    for d in DATES[:2]:
        for r in order_rows[d]:
            k = r["offset"]
            g.setdefault(k, 0.0)
            if r["sample"] is not None:
                g[k] += float(pa.scalar(r["sample"], pa.float32()).as_py())
    keys = sorted(g, key=lambda k: (k is not None, k if k is not None else 0))
    # q's sum over reals returns a real, accumulated in single precision: this
    # double-precision reference agrees only to float32 tolerance
    add("orders_value_by_group", "select sum sample by offset from orders",
        ["offset", "sample"], [["" if k is None else k, q_float(g[k])] for k in keys],
        desc="real sum (a real in q), SQL keyword column names, null key", float_rel=1e-4)
    # 5: count by venue on one date, with a q timestamp filter
    c = {}
    for r in order_rows[DATES[0]]:
        if r["ts"] >= (DATES[0] - dt.date(1970, 1, 1)).days * 86_400 * NS + 10 * 3600 * NS:
            c[r["venue"]] = c.get(r["venue"], 0) + 1
    add("orders_after_10", "select n:count i by venue from orders where date=2026.07.01, ts>=2026.07.01D10:00:00",
        ["venue", "n"], [[k, c[k]] for k in sorted(c)], desc="timestamp filter, keyed count")
    # 6: last order per side: q `select last order, last ts by side`
    last = {}
    for d in DATES[:2]:
        for r in order_rows[d]:
            last[r["side"]] = r
    add("orders_last_by_side", "select last order, last ts, last settle by side from orders",
        ["side", "order", "ts", "settle"],
        [[k, last[k]["order"], q_ts(dt.date(1970, 1, 1) + dt.timedelta(days=last[k]["ts"] // (86_400 * NS)),
                                    last[k]["ts"] % (86_400 * NS)), q_date(last[k]["settle"])]
         for k in sorted(last)],
        desc="last by key, timestamp and date output")
    # 7: reference table lookup with lj
    names = {i[0]: i for i in inst}
    rows = []
    for s in sorted(SYMS):
        n = sum(1 for r in fx_rows[d2] if r[1] == s)
        i = names.get(s)
        rows.append([s, n, i[1] if i else "", i[2] if i else ""])
    add("fx_count_lj_instruments",
        "(select n:count i by sym from fx where date=2026.07.02) lj `sym xkey select sym, name, lot from instruments",
        ["sym", "n", "name", "lot"], rows, desc="lj to a reference table, missing key gives nulls")
    # 8: in-memory CSV table: buys of one sym, in table (time) order
    sel = [r for r in ticks if r[1] == "USDJPY" and r[4] == "1"]
    add("ticks_usdjpy_buys", "select time, price, size from ticks where sym=`USDJPY, buy",
        ["time", "price", "size"], [[r[0], r[2], r[3]] for r in sel],
        desc="q time column, null long, from a CSV export")
    # 9: parameterised: one sym, a list of venues
    c = {}
    for d in DATES[:2]:
        for r in order_rows[d]:
            if r["venue"] in ("EBS", "LMAX") and r["side"] == "B":
                c[r["venue"]] = c.get(r["venue"], 0) + (r["qty"] or 0)
    add("orders_qty_param", "select sum qty by venue from orders where side=\"B\", venue in venues",
        ["venue", "qty"], [[k, c[k]] for k in sorted(c)], desc="list parameter")

    with open(out / "queries.jsonl", "w") as f:
        for q in queries:
            f.write(json.dumps(q) + "\n")
    (out / "params.json").write_text(json.dumps({"venues": ["EBS", "LMAX"]}, indent=1) + "\n")
    print(f"wrote fixture to {out}: fx {sum(len(v) for v in fx_rows.values())} rows, "
          f"orders {sum(len(v) for v in order_rows.values())} rows, ticks {len(ticks)} rows, "
          f"{len(queries)} queries")


if __name__ == "__main__":
    main()
