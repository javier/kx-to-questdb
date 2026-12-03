#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12"
# dependencies = ["pyarrow==26.0.1"]
# ///
"""Second synthetic kdb+ export, deliberately unlike TAQ and unlike the
first fixture (tests/synthetic):

  book/2026.06/, book/2026.07/   q MONTH partitions (no day date in the path);
                                 two q timestamps; bid/ask price and size
                                 arrays of varying length, some empty; rows
                                 in receive order, NOT exchange-time order
  executions.parquet             written by an exporter that keeps q's raw
                                 integers: timestamp = ns since 2000.01.01,
                                 date = days since 2000, month = months since
                                 2000, datetime = float days; unique order ids
                                 (VARCHAR, not SYMBOL); a symbol list column;
                                 SQL keyword names (user, index)
  accounts.csv                   q CSV text: commas, quotes, newlines and
                                 Unicode inside strings, 0w, null dates,
                                 columns named limit and date
  sensors.parquet                no date anywhere; timespans that are
                                 durations (negative, over a day)
  empty.parquet                  zero rows
  meta/                          meta for book (console), executions and accounts
                                 (CSV); none for sensors and empty

References are computed here in Python following q semantics, written as
q's `save` would (q text formats). They are not output of a real q process.

Usage: uv run make_fixture.py OUT
"""
import argparse
import csv
import datetime as dt
import json
import random
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

NS = 10**9
DAY = 86_400 * NS
EPOCH2000 = 946_684_800 * NS
INSTR = ["BTC-USD-PERP", "ETH-USD-PERP", "SOL-USD", "XRP-EUR"]
ACCOUNTS = ["acc-001", "acc-002", "acc-003", "acc-004", "acc-005"]


def ns_of(d: dt.date, h=0, m=0, s=0):
    return (d - dt.date(1970, 1, 1)).days * DAY + ((h * 60 + m) * 60 + s) * NS


def q_ts(ns):
    if ns is None:
        return ""
    d = dt.date(1970, 1, 1) + dt.timedelta(days=ns // DAY)
    r = ns % DAY
    return f"{d:%Y.%m.%d}D{r // 3600 // NS:02}:{r // 60 // NS % 60:02}:{r // NS % 60:02}.{r % NS:09}"


def q_float(x):
    if x is None or x != x:
        return ""
    if x == float("inf"):
        return "0w"
    r = repr(float(x))
    return r[:-2] if r.endswith(".0") else r


def q_minute(ns):
    r = ns % DAY
    return f"{r // 3600 // NS:02}:{r // 60 // NS % 60:02}"


def write_csv(path, header, rows):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("out", type=Path)
    a = p.parse_args()
    rnd = random.Random(7)
    out = a.out
    exp, meta, ref = out / "export", out / "meta", out / "reference"
    for d in (exp, meta, ref):
        d.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------- book
    # month partitions; rows in receive order; exchTime jitters behind recvTime
    book = []  # (month, row dict) in file order
    idx = 0
    for month, days in (("2026.06", [dt.date(2026, 6, 30)]), ("2026.07", [dt.date(2026, 7, 1), dt.date(2026, 7, 2)])):
        rows = []
        for day in days:
            recv = ns_of(day, 13)
            mid = {i: 100.0 * (k + 1) for k, i in enumerate(INSTR)}
            for _ in range(4000):
                recv += rnd.choice([1_000, 50_000, 3_000_000, 100_000_000])
                ins = rnd.choice(INSTR)
                mid[ins] = round(mid[ins] * (1 + rnd.choice([-1, 0, 1]) * 0.0005), 2)
                depth = rnd.choice([0, 1, 3, 5])
                idx += 1
                rows.append({
                    "index": idx,
                    "exchTime": recv - rnd.choice([0, 0, 2_000_000, 40_000_000, 250_000_000]),
                    "recvTime": recv,
                    "instrument": ins,
                    "bidPx": [round(mid[ins] - 0.5 * (l + 1), 2) for l in range(depth)],
                    "bidSz": [float(rnd.randint(1, 50)) for _ in range(depth)],
                    "askPx": [round(mid[ins] + 0.5 * (l + 1), 2) for l in range(depth)],
                    "askSz": [float(rnd.randint(1, 50)) for _ in range(depth)],
                    "venue": rnd.choice(["DERIBIT", "BINANCE", "COINBASE"]),
                })
        d = exp / "book" / month
        d.mkdir(parents=True, exist_ok=True)
        fl = pa.list_(pa.float64())
        pq.write_table(pa.table({
            "index": pa.array([r["index"] for r in rows], pa.int64()),
            "exchTime": pa.array([r["exchTime"] for r in rows], pa.timestamp("ns")),
            "recvTime": pa.array([r["recvTime"] for r in rows], pa.timestamp("ns")),
            "instrument": pa.array([r["instrument"] for r in rows]).dictionary_encode(),
            "bidPx": pa.array([r["bidPx"] for r in rows], fl),
            "bidSz": pa.array([r["bidSz"] for r in rows], fl),
            "askPx": pa.array([r["askPx"] for r in rows], fl),
            "askSz": pa.array([r["askSz"] for r in rows], fl),
            "venue": pa.array([r["venue"] for r in rows]).dictionary_encode(),
        }), d / "book.parquet")
        book += rows
    (meta / "book.txt").write_text(
        "c         | t f a\n"
        "----------| -----\n"
        "month     | m\n"
        "index     | j\n"
        "exchTime  | p\n"
        "recvTime  | p\n"
        "instrument| s   g\n"
        "bidPx     | F\n"
        "bidSz     | F\n"
        "askPx     | F\n"
        "askSz     | F\n"
        "venue     | s\n")

    # ------------------------------------------------------------ fills
    fills = []
    for day in (dt.date(2026, 7, 1), dt.date(2026, 7, 2)):
        t = ns_of(day, 13, 0, 5)
        for _ in range(3000):
            t += rnd.choice([0, 1, 5_000_000, 700_000_000])
            ins = rnd.choice(INSTR)
            fills.append({
                "ts": t,
                "orderId": f"{rnd.choice('ABC')}{rnd.randint(0, 99999):05d}-{len(fills)}",
                "user": rnd.choice(ACCOUNTS),
                "instrument": ins,
                "qty": rnd.choice([0.5, 1.0, 2.0, 10.0, 0.001]),
                "price": round(100.0 * (INSTR.index(ins) + 1) * (1 + rnd.uniform(-0.01, 0.01)), 2),
                "fee": rnd.choice([0.01, 0.02, float("nan"), 0.0]),
                "liquidity": rnd.choice(["M", "T"]),
                "tradeDate": (day - dt.date(2000, 1, 1)).days,
                "settleMonth": (day.year - 2000) * 12 + day.month,  # next month
                "entered": (t - EPOCH2000) / DAY - 0.5 / 86_400,      # q datetime, 0.5 s earlier
                "tags": rnd.choice([["algo"], ["algo", "dma"], [], ["manual"]]),
            })
    pq.write_table(pa.table({
        "ts": pa.array([f["ts"] - EPOCH2000 for f in fills], pa.int64()),
        "orderId": pa.array([f["orderId"] for f in fills]),
        "user": pa.array([f["user"] for f in fills]).dictionary_encode(),
        "instrument": pa.array([f["instrument"] for f in fills]).dictionary_encode(),
        "qty": pa.array([f["qty"] for f in fills], pa.float32()),
        "price": pa.array([f["price"] for f in fills], pa.float64()),
        "fee": pa.array([f["fee"] for f in fills], pa.float64()),
        "liquidity": pa.array([f["liquidity"] for f in fills]),
        "tradeDate": pa.array([f["tradeDate"] for f in fills], pa.int32()),
        "settleMonth": pa.array([f["settleMonth"] for f in fills], pa.int32()),
        "entered": pa.array([f["entered"] for f in fills], pa.float64()),
        "tags": pa.array([f["tags"] for f in fills], pa.list_(pa.string())),
    }), exp / "executions.parquet")
    write_csv(meta / "executions.csv", ["c", "t", "f", "a"], [
        ["ts", "p", "", "s"], ["orderId", "s", "", ""], ["user", "s", "accounts", "g"],
        ["instrument", "s", "", "g"], ["qty", "e", "", ""], ["price", "f", "", ""],
        ["fee", "f", "", ""], ["liquidity", "c", "", ""], ["tradeDate", "d", "", ""],
        ["settleMonth", "m", "", ""], ["entered", "z", "", ""], ["tags", "S", "", ""]])

    # --------------------------------------------------------- accounts
    acc = [
        ("acc-001", "Müller & Söhne, GmbH", "DE", 1_000_000.0, "2019.03.04", 1, 2),
        ("acc-002", 'The "Quoted" Fund', "US", float("inf"), "2020.11.30", 1, 1),
        ("acc-003", "Línea 1\nLínea 2", "ES", 250_000.5, "", 0, 3),
        ("acc-004", "東京トレーディング", "JP", 0.0, "2024.01.15", 1, 2),
        ("acc-006", "Dormant, Inc.", "GB", 10.0, "2010.06.01", 0, 3),
    ]
    write_csv(exp / "accounts.csv", ["user", "name", "country", "limit", "date", "active", "tier"],
              [[u, n, c, q_float(l), d, b, t] for u, n, c, l, d, b, t in acc])
    write_csv(meta / "accounts.csv", ["c", "t", "f", "a"], [
        ["user", "s", "", "u"], ["name", "C", "", ""], ["country", "s", "", ""],
        ["limit", "f", "", ""], ["date", "d", "", ""], ["active", "b", "", ""], ["tier", "h", "", ""]])

    # ---------------------------------------------------------- sensors
    sens = []
    for i in range(500):
        sens.append((rnd.choice([-3_600 * NS, -1, 0, 90 * 60 * NS, 2 * DAY + 5 * NS, 30 * DAY]),
                     rnd.choice(["C", "F", "bar"]), round(rnd.uniform(-40, 120), 3)))
    pq.write_table(pa.table({
        "t": pa.array([s[0] for s in sens], pa.duration("ns")),
        "unit": pa.array([s[1] for s in sens]).dictionary_encode(),
        "reading": pa.array([s[2] for s in sens], pa.float64()),
    }), exp / "sensors.parquet")

    # ------------------------------------------------------------ empty
    pq.write_table(pa.table({"ts": pa.array([], pa.timestamp("ns")),
                             "sym": pa.array([], pa.string()),
                             "x": pa.array([], pa.float64())}), exp / "empty.parquet")

    # ------------------------------------------------ queries + references
    queries = []

    def add(qid, q, header, rows, ordered=True, desc="", float_rel=None):
        rec = {"id": qid, "q": q, "ordered": ordered, "description": desc}
        if float_rel:
            rec["float_rel"] = float_rel
        queries.append(rec)
        if header is not None:
            write_csv(ref / f"{qid}.csv", header, rows)

    def first(xs):
        return xs[0] if xs else None

    # 1. `select by k from t`: last row per key, keyed result sorted by key;
    #    over the HDB the table order is month, then file order
    last = {}
    for r in book:
        last[r["instrument"]] = r
    add("book_last_by_instrument",
        "select by instrument from book",
        ["instrument", "month", "index", "exchTime", "recvTime", "venue"],
        [[k, "2026.07m", last[k]["index"], q_ts(last[k]["exchTime"]), q_ts(last[k]["recvTime"]), last[k]["venue"]]
         for k in sorted(last)],
        desc="select by with no aggregate: last row per key; array columns not saved (CSV)")
    queries[-1]["q"] = "select instrument, month, index, exchTime, recvTime, venue from select by instrument from book"
    # 2. first each over a nested column, one day, table (receive) order
    sel = [r for r in book if r["instrument"] == "ETH-USD-PERP"
           and r["recvTime"] // DAY == ns_of(dt.date(2026, 7, 2)) // DAY]
    add("book_best_eth",
        "select recvTime, exchTime, bestBid:first each bidPx, bestAsk:first each askPx, depth:count each bidPx "
        "from book where month=2026.07m, instrument=`$\"ETH-USD-PERP\", recvTime.date=2026.07.02",
        ["recvTime", "exchTime", "bestBid", "bestAsk", "depth"],
        [[q_ts(r["recvTime"]), q_ts(r["exchTime"]), q_float(first(r["bidPx"])), q_float(first(r["askPx"])),
          len(r["bidPx"])] for r in sel],
        desc="first each / count each over arrays; empty arrays give null; table order is receive order")
    # 3. wavg by two keys from raw-epoch fills
    g = {}
    for f in fills:
        if f["liquidity"] != "T":
            continue
        k = (f["user"], f["tradeDate"])
        s = g.setdefault(k, [0.0, 0.0, 0, 0.0])
        q32 = float(pa.scalar(f["qty"], pa.float32()).as_py())
        s[0] += q32 * f["price"]
        s[1] += q32
        s[2] += 1
        if f["fee"] == f["fee"]:
            s[3] += f["fee"]
    add("fills_vwap_by_user_day",
        "select vwap:qty wavg price, n:count i, fees:sum fee by user, tradeDate from executions where liquidity=\"T\"",
        ["user", "tradeDate", "vwap", "n", "fees"],
        [[u, (dt.date(2000, 1, 1) + dt.timedelta(days=d)).strftime("%Y.%m.%d"), q_float(v[0] / v[1]), v[2], q_float(v[3])]
         for (u, d), v in sorted(g.items())],
        desc="wavg, two keys, raw q date ints, NaN fees skipped by sum")
    # 4. like on a VARCHAR id
    sel = [f for f in fills if f["orderId"].startswith("A1")]
    add("fills_like",
        "select ts, orderId, qty from executions where orderId like \"A1*\"",
        ["ts", "orderId", "qty"],
        [[q_ts(f["ts"]), f["orderId"], q_float(float(pa.scalar(f["qty"], pa.float32()).as_py()))] for f in sel],
        desc="like on high-cardinality ids, raw q timestamp ints")
    # 5. xbar on ts.minute: the minute drops the date, so both days merge
    b = {}
    for f in fills:
        m = (f["ts"] % DAY) // (60 * NS)
        k = m - m % 15
        b[k] = b.get(k, 0.0) + float(pa.scalar(f["qty"], pa.float32()).as_py())
    add("fills_qty_15m",
        "select qty:sum qty by minute:15 xbar ts.minute from executions",
        ["minute", "qty"],
        [[f"{k // 60:02}:{k % 60:02}", q_float(v)] for k, v in sorted(b.items())],
        desc="xbar on time of day: buckets merge across dates; real sum (a real in q)",
        float_rel=1e-4)
    # 6. aj against the book sorted by exchange time
    srt = sorted(book, key=lambda r: r["exchTime"])  # stable, like xasc
    by = {}
    for r in srt:
        by.setdefault(r["instrument"], []).append(r)
    rows = []
    for f in fills[:400]:
        cands = by[f["instrument"]]
        lo, hi = 0, len(cands)
        while lo < hi:
            mid = (lo + hi) // 2
            if cands[mid]["exchTime"] <= f["ts"]:
                lo = mid + 1
            else:
                hi = mid
        hit = cands[lo - 1] if lo else None
        rows.append([f["instrument"], q_ts(f["ts"]), q_float(f["price"]),
                     q_float(first(hit["bidPx"])) if hit else "",
                     q_float(first(hit["askPx"])) if hit else ""])
    add("fills_aj_book",
        "select instrument, time, price, bid:first each bidPx, ask:first each askPx from "
        "aj[`instrument`time; select instrument, time:ts, price from 400#executions; "
        "`time xasc select instrument, time:exchTime, bidPx, askPx from book]",
        ["instrument", "time", "price", "bid", "ask"], rows,
        desc="aj on an unsorted table after xasc; prevailing book at each fill")
    # 7. lj to the CSV accounts table; acc-005 has no account row
    c = {}
    for f in fills:
        c[f["user"]] = c.get(f["user"], 0) + 1
    accd = {x[0]: x for x in acc}
    add("fills_per_account_lj",
        "(select n:count i by user from executions) lj `user xkey select user, name, limit, date from accounts",
        ["user", "n", "name", "limit", "date"],
        [[u, c[u], accd[u][1] if u in accd else "", q_float(accd[u][3]) if u in accd else "",
          accd[u][4] if u in accd else ""] for u in sorted(c)],
        desc="lj to a CSV table: Unicode, commas, quotes, newline in strings, 0w, null date")
    # 8. durations, no date anywhere
    s = {}
    for t, u, v in sens:
        if -3_600 * NS <= t <= 2 * DAY:
            x = s.setdefault(u, [0.0, 0])
            x[0] += v
            x[1] += 1
    add("sensors_avg_window",
        "select avg reading, n:count i by unit from sensors where t within -0D01:00 2D00:00",
        ["unit", "reading", "n"], [[u, q_float(v[0] / v[1]), v[1]] for u, v in sorted(s.items())],
        desc="timespans as durations (negative, over a day)")
    # 9. empty table
    add("empty_select", "select from empty", ["ts", "sym", "x"], [], desc="zero rows")
    # 10. a q function whose body is not available: must be skipped, not guessed
    add("risk_report", ".risk.report[`acc-001; 2026.07.01]", None, [],
        desc="server-side q function: translator must skip")

    # 11-12. q functions SQL cannot express (a scan with a reset), with their
    # source, as the kdb+ side provides it: must become Python ports.
    # References follow q semantics (code.kx.com/q): `lj` with a keyed table;
    # a user without an account gets a null limit, and "any value exceeds a
    # null" (q/basics/comparison, "Nulls"), so `l<x+y` is true and that user
    # resets on every fill; 0w never resets; a binary scan `x f\y` starts
    # from f[x; first y] and yields one result per item of y
    # (q/ref/accumulators, "Binary application"), per group under `by`; keyed
    # results sort by key; `xasc` is stable.
    funcs = (
        "/ running notional per user in time order; reset to zero when a fill would\n"
        "/ take it above the user's limit (accounts.limit; users without an account\n"
        "/ get a null limit)\n"
        ".risk.expo:{[t]\n"
        "  t:t lj `user xkey select user, lim:limit from accounts;\n"
        "  update expo:{[l;x;y] $[l<x+y; 0f; x+y]}[first lim]\\[0f; notional] by user from t}\n"
        "\n"
        ".risk.breaches:{[]\n"
        "  t:`ts xasc select ts, user, notional:qty*price from executions;\n"
        "  select breaches:sum expo=0f, expo:last expo by user from .risk.expo t}\n"
        "\n"
        "riskEod:([] date:`date$(); user:`symbol$(); breaches:`long$(); expo:`float$())\n"
        "\n"
        "/ end of day job: per-user state for one trade date, appended to riskEod\n"
        ".risk.eod:{[d]\n"
        "  t:`ts xasc select ts, user, notional:qty*price from executions where tradeDate=d;\n"
        "  r:0!select breaches:sum expo=0f, expo:last expo by user from .risk.expo t;\n"
        "  `riskEod upsert `date`user`breaches`expo xcols update date:d from r;}\n")
    limit = {x[0]: x[3] for x in acc}  # users without an account: no key, null limit

    def risk(rows):
        """rows: fills in table order -> {user: (breaches, expo)} as q computes it"""
        rows = sorted(rows, key=lambda f: f["ts"])  # `ts xasc` is stable
        state = {}
        for f in rows:
            u = f["user"]
            y = float(pa.scalar(f["qty"], pa.float32()).as_py()) * f["price"]
            b, x = state.get(u, (0, 0.0))
            lim = limit.get(u)
            if lim is None or lim < x + y:  # q: a null limit is less than any number
                b, x = b + 1, 0.0
            else:
                x = x + y
            state[u] = (b, x)
        return state

    r = risk(fills)
    add("risk_breaches", ".risk.breaches[]", ["user", "breaches", "expo"],
        [[u, r[u][0], q_float(r[u][1])] for u in sorted(r)],
        desc="scan with a reset per user (not expressible in SQL): Python port")
    rows = []
    for d in sorted({f["tradeDate"] for f in fills}):
        r = risk([f for f in fills if f["tradeDate"] == d])
        ds = (dt.date(2000, 1, 1) + dt.timedelta(days=d)).strftime("%Y.%m.%d")
        rows += [[ds, u, r[u][0], q_float(r[u][1])] for u in sorted(r)]
    add("risk_eod", ".risk.eod each 2026.07.01 2026.07.02; select from riskEod",
        ["date", "user", "breaches", "expo"], rows,
        desc="end of day job writing a table (write-back): Python port, safe to rerun")
    for q in queries[-2:]:
        q["functions"] = funcs

    with open(out / "queries.jsonl", "w") as f:
        for q in queries:
            f.write(json.dumps(q) + "\n")
    (out / "params.json").write_text("{}\n")
    print(f"wrote fixture to {out}: book {len(book)}, fills {len(fills)}, accounts {len(acc)}, "
          f"sensors {len(sens)}, {len(queries)} queries")


if __name__ == "__main__":
    main()
