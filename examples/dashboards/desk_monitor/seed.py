#!/usr/bin/env python3
"""Seed a throwaway QuestDB with a synthetic US equities trading day for the
desk monitor example: demo_trades, demo_quotes, demo_book (the order book at
the close) and demo_adv (average daily volume). Eight fictional tickers,
today 14:30 to 21:00 UTC, one trade every 250 ms:

- symbols: weighted, so busy names trade several times more than quiet ones;
- venues: weighted like US equity flow, with off-exchange reports (D, the
  FINRA TRF) the largest share, then Nasdaq (Q), NYSE (N), Arca (P), Cboe
  BZX (Z) and EDGX (K), IEX (V) and Nasdaq PSX (X);
- prices: a random walk per symbol around its own level, plus a drift, so
  some symbols end the day up and some down;
- sizes: heavy tailed, larger for cheaper stocks, with the U-shaped
  intraday volume curve (busy open and close, quiet middle);
- quotes: one per trade, spreads that differ by symbol and are wider just
  after the open;
- book: 20 price levels a side from the closing quote, sizes growing away
  from the touch, with an occasional large resting order;
- average daily volume: the day's volume times a per-symbol factor, so
  some names are running ahead of their average and some behind.

Drops and recreates those four tables only: never point it at a QuestDB
holding real data.

  python3 -I examples/dashboards/desk_monitor/seed.py host:port
"""
import json
import sys
import urllib.parse
import urllib.request

if len(sys.argv) != 2:
    sys.exit(__doc__)
HOST = sys.argv[1]

# symbol: (weight, price level, drift over the day, spread factor, ADV factor)
SYMS = {
    "NOVA": (0.20, 311.2, 0.026, 0.8, 0.95),
    "ACME": (0.17, 182.4, 0.012, 1.0, 1.18),
    "SOLR": (0.14, 215.8, 0.016, 0.9, 1.05),
    "QNTM": (0.12, 142.7, -0.023, 1.3, 0.82),
    "ORBT": (0.11, 88.9, -0.007, 1.7, 1.10),
    "GLBX": (0.10, 47.6, -0.018, 2.6, 1.25),
    "RIVR": (0.09, 64.3, 0.004, 2.1, 0.78),
    "PYRA": (0.07, 23.15, 0.009, 4.2, 1.32),
}
VENUES = {"D": 0.37, "Q": 0.16, "N": 0.13, "P": 0.10, "Z": 0.09, "K": 0.08, "V": 0.04, "X": 0.03}
N = 93_600   # 6.5 hours at 4 trades a second
OPEN = "dateadd('m', 870, timestamp_floor('d', now()))"
CLOSE = "dateadd('m', 1260, timestamp_floor('d', now()))"


def case(i, fmt="{}"):
    """CASE sym WHEN ... THEN <field i of SYMS> END."""
    return "CASE sym " + " ".join(f"WHEN '{s}' THEN {fmt.format(v[i])}" for s, v in SYMS.items()) + " END"


def weighted(var, weights):
    """CASE on a uniform random column picking a key with the given weights."""
    out, acc = [], 0.0
    for k, w in list(weights.items())[:-1]:
        acc += w
        out.append(f"WHEN {var} < {acc:.4f} THEN '{k}'")
    return "CASE " + " ".join(out) + f" ELSE '{list(weights)[-1]}' END"


STMTS = [
    "DROP TABLE IF EXISTS demo_trades",
    "DROP TABLE IF EXISTS demo_quotes",
    "DROP TABLE IF EXISTS demo_book",
    "DROP TABLE IF EXISTS demo_adv",
    f"""CREATE TABLE demo_trades AS (
  WITH r AS (
    SELECT dateadd('T', (x * 250)::int, {OPEN}) ts, rnd_double() us, rnd_double() ue,
           rnd_symbol('B', 'S') side, rnd_double() * 2 - 1 noise, rnd_double() u, x
    FROM long_sequence({N})
  ), t AS (
    SELECT ts, {weighted('us', {s: v[0] for s, v in SYMS.items()})}::symbol sym,
           {weighted('ue', VENUES)}::symbol ex, side, noise, u, x
    FROM r
  ), w AS (
    SELECT ts, sym, ex, side, u, x,
           sum(noise) OVER (PARTITION BY sym ORDER BY ts ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) walk
    FROM t
  )
  SELECT ts, sym, ex, side,
         round({case(1)} * (1 + 0.0005 * walk + {case(2)} * x / {N}.0), 2) price,
         (100 * ceil(-ln(u) * 2.5 * power(150.0 / {case(1)}, 0.6)
                     * (1 + 2 * exp(-x / 7200.0) + 1.5 * exp(-({N} - x) / 7200.0))))::long size
  FROM w
) TIMESTAMP(ts) PARTITION BY DAY""",
    "SELECT wait_wal_table('demo_trades')",   # the quotes and book are built from the trades
    f"""CREATE TABLE demo_quotes AS (
  SELECT ts, sym, ex, round(price - h - 0.005, 2) bid, round(price + h + 0.005, 2) ask, bsize, asize
  FROM (
    SELECT ts, sym, ex, price,
           price * {case(3)} * (1.5 + rnd_double() * 2)
             * (1 + 1.2 * exp(-datediff('s', {OPEN}, ts) / 1500.0)) / 2e4 h,
           100 * (1 + rnd_long(0, 40, 0)) bsize,
           100 * (1 + rnd_long(0, 40, 0)) asize
    FROM demo_trades
  )
) TIMESTAMP(ts) PARTITION BY DAY""",
    "SELECT wait_wal_table('demo_quotes')",
    f"""CREATE TABLE demo_book AS (
  WITH top AS (SELECT sym, bid, ask FROM demo_quotes LATEST ON ts PARTITION BY sym),
       lv AS (SELECT x lvl FROM long_sequence(20)),
       side AS (
         SELECT sym, 'bid' side, lvl, round(bid - (lvl - 1) * greatest(0.01, round(bid * 0.00015, 2)), 2) price
         FROM top CROSS JOIN lv
         UNION ALL
         SELECT sym, 'ask' side, lvl, round(ask + (lvl - 1) * greatest(0.01, round(ask * 0.00015, 2)), 2) price
         FROM top CROSS JOIN lv
       )
  SELECT {CLOSE} ts, sym::symbol sym, side::symbol side, lvl, price,
         (100 * ceil((2 + rnd_double() * 6) * (1 + 0.3 * lvl) * power(150.0 / price, 0.6)
                     * CASE WHEN rnd_double() < 0.08 THEN 5 ELSE 1 END))::long size
  FROM side
) TIMESTAMP(ts) PARTITION BY DAY""",
    "CREATE TABLE demo_adv (as_of TIMESTAMP, sym SYMBOL, adv LONG) TIMESTAMP(as_of)",
    f"""INSERT INTO demo_adv
  SELECT timestamp_floor('d', now()) as_of, sym, (round(sum(size) * {case(4)} / 1e5) * 1e5)::long adv
  FROM demo_trades""",
]


def run(sql):
    q = urllib.parse.urlencode({"query": sql})
    with urllib.request.urlopen(f"http://{HOST}/exec?{q}", timeout=120) as r:
        return json.loads(r.read())


for s in STMTS:
    body = run(s)
    if "error" in body:
        sys.exit(f"{s.split(chr(10))[0]}: {body['error']}")
    print(s.split("\n")[0][:60], "->", body.get("ddl") or body.get("dml") or "ok")
for t in ("demo_trades", "demo_quotes", "demo_book", "demo_adv"):
    run(f"SELECT wait_wal_table('{t}')")
    print(t, run(f"SELECT count() FROM {t}")["dataset"][0][0])
