#!/usr/bin/env python3
"""Seed a throwaway QuestDB with a synthetic equities trading day for the desk
monitor example: demo_trades, demo_quotes and demo_adv (average daily
volume). Eight fictional tickers, today 14:30 to 21:00 UTC (the US session),
one trade every 250 ms:

- prices: a random walk per symbol around its own level, plus a drift, so
  some symbols end the day up and some down;
- trade sizes: heavy tailed, with the U-shaped intraday volume curve (busy
  open and close, quiet middle);
- quotes: one per trade, spreads that differ by symbol and are wider just
  after the open.

Drops and recreates those three tables only: never point it at a QuestDB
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

SYMS = ["ACME", "GLBX", "NOVA", "ORBT", "PYRA", "QNTM", "RIVR", "SOLR"]
LEVEL = {"ACME": 182.4, "GLBX": 47.6, "NOVA": 311.2, "ORBT": 88.9, "PYRA": 23.15, "QNTM": 142.7,
         "RIVR": 64.3, "SOLR": 215.8}
DRIFT = {"ACME": 0.012, "GLBX": -0.018, "NOVA": 0.026, "ORBT": -0.007, "PYRA": 0.009, "QNTM": -0.023,
         "RIVR": 0.004, "SOLR": 0.016}
SPREAD = {"ACME": 1.0, "GLBX": 2.6, "NOVA": 0.8, "ORBT": 1.7, "PYRA": 4.2, "QNTM": 1.3, "RIVR": 2.1,
          "SOLR": 0.9}
ADV = {"ACME": 5_900_000, "GLBX": 6_400_000, "NOVA": 4_800_000, "ORBT": 5_200_000, "PYRA": 7_100_000,
       "QNTM": 5_600_000, "RIVR": 4_500_000, "SOLR": 6_000_000}
N = 93_600   # 6.5 hours at 4 trades a second


def case(d, fmt="{}"):
    return "CASE sym " + " ".join(f"WHEN '{k}' THEN {fmt.format(v)}" for k, v in d.items()) + " END"


OPEN = "dateadd('m', 870, timestamp_floor('d', now()))"
STMTS = [
    "DROP TABLE IF EXISTS demo_trades",
    "DROP TABLE IF EXISTS demo_quotes",
    "DROP TABLE IF EXISTS demo_adv",
    f"""CREATE TABLE demo_trades AS (
  WITH t AS (
    SELECT dateadd('T', (x * 250)::int, {OPEN}) ts,
           rnd_symbol({", ".join(f"'{s}'" for s in SYMS)}) sym,
           rnd_symbol('N', 'P', 'Q', 'Z', 'K', 'V') ex,
           rnd_symbol('B', 'S') side,
           rnd_double() * 2 - 1 noise,
           rnd_double() u,
           x
    FROM long_sequence({N})
  ), w AS (
    SELECT ts, sym, ex, side, u, x,
           sum(noise) OVER (PARTITION BY sym ORDER BY ts ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) walk
    FROM t
  )
  SELECT ts, sym, ex, side,
         round({case(LEVEL)} * (1 + 0.0009 * walk + {case(DRIFT)} * x / {N}.0), 2) price,
         (100 * ceil(-ln(u) * 3 * (1 + 2 * exp(-x / 7200.0) + 1.5 * exp(-({N} - x) / 7200.0))))::long size
  FROM w
) TIMESTAMP(ts) PARTITION BY DAY""",
    "SELECT wait_wal_table('demo_trades')",   # the quotes are built from the trades
    f"""CREATE TABLE demo_quotes AS (
  SELECT ts, sym, ex, round(price - h - 0.005, 2) bid, round(price + h + 0.005, 2) ask, bsize, asize
  FROM (
    SELECT ts, sym, ex, price,
           price * {case(SPREAD)} * (1.5 + rnd_double() * 2)
             * (1 + 1.2 * exp(-datediff('s', {OPEN}, ts) / 1500.0)) / 2e4 h,
           100 * (1 + rnd_long(0, 40, 0)) bsize,
           100 * (1 + rnd_long(0, 40, 0)) asize
    FROM demo_trades
  )
) TIMESTAMP(ts) PARTITION BY DAY""",
    "CREATE TABLE demo_adv (as_of TIMESTAMP, sym SYMBOL, adv LONG) TIMESTAMP(as_of)",
    "INSERT INTO demo_adv VALUES " + ", ".join(f"(timestamp_floor('d', now()), '{s}', {v})" for s, v in ADV.items()),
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
for t in ("demo_trades", "demo_quotes", "demo_adv"):
    run(f"SELECT wait_wal_table('{t}')")
    print(t, run(f"SELECT count() FROM {t}")["dataset"][0][0])
