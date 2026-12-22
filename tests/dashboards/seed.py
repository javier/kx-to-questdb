"""Seed a throwaway QuestDB with small synthetic tables for today: trade and
quote, shaped like the TAQ dashboard fixture's sources, and flows, edges,
sites, limits and booktree for the panels fixture. Drops those tables first: never
point it at a QuestDB holding real data.

  python3 -I tests/dashboards/seed.py localhost:9000
"""
import json
import sys
import urllib.parse
import urllib.request

if len(sys.argv) != 2:
    sys.exit(__doc__)
HOST = sys.argv[1]

STMTS = [
    "DROP TABLE IF EXISTS trade",
    "DROP TABLE IF EXISTS quote",
    "DROP TABLE IF EXISTS flows",
    "DROP TABLE IF EXISTS edges",
    "DROP TABLE IF EXISTS sites",
    "DROP TABLE IF EXISTS limits",
    "DROP TABLE IF EXISTS booktree",
    """CREATE TABLE trade (time TIMESTAMP_NS, sym SYMBOL, ex SYMBOL, price DOUBLE, size LONG, cond VARCHAR)
       TIMESTAMP(time) PARTITION BY DAY""",
    """CREATE TABLE quote (time TIMESTAMP_NS, sym SYMBOL, ex SYMBOL, bid DOUBLE, ask DOUBLE, bsize LONG, asize LONG)
       TIMESTAMP(time) PARTITION BY DAY""",
    """INSERT INTO trade SELECT
         dateadd('s', (x * 7)::int, timestamp_floor('d', now()))::timestamp_ns + 32400000000000L,
         rnd_symbol('ZION', 'ZBRA', 'ZTS', 'ZM'), rnd_symbol('N', 'P', 'Q', 'Z', 'K'),
         100 + rnd_double() * 5, 100 * (1 + rnd_long(0, 9, 0)), rnd_str('@', 'F', 'I', 'T')
       FROM long_sequence(3000)""",
    """INSERT INTO quote SELECT
         dateadd('s', (x * 5)::int, timestamp_floor('d', now()))::timestamp_ns + 32400000000000L,
         rnd_symbol('ZION', 'ZBRA', 'ZTS', 'ZM'), rnd_symbol('N', 'P', 'Q', 'Z', 'K'),
         100 + rnd_double() * 5, 100.05 + rnd_double() * 5, 100 * (1 + rnd_long(0, 9, 0)),
         100 * (1 + rnd_long(0, 9, 0))
       FROM long_sequence(4000)""",
    """CREATE TABLE flows (ts TIMESTAMP, desk SYMBOL, venue SYMBOL, notional DOUBLE) TIMESTAMP(ts) PARTITION BY DAY""",
    """INSERT INTO flows SELECT dateadd('m', x::int, now()), rnd_symbol('rates', 'fx', 'equities'),
         rnd_symbol('LSE', 'NYSE', 'XETRA', 'CME'), rnd_double() * 1e6 FROM long_sequence(200)""",
    """CREATE TABLE edges (ts TIMESTAMP, src SYMBOL, dst SYMBOL) TIMESTAMP(ts) PARTITION BY DAY""",
    """INSERT INTO edges SELECT dateadd('m', x::int, now()), rnd_symbol('gw1', 'gw2', 'hdb', 'rdb'),
         rnd_symbol('tp', 'hdb', 'rdb', 'fh1') FROM long_sequence(40)""",
    """CREATE TABLE sites (ts TIMESTAMP, name SYMBOL, lat DOUBLE, lon DOUBLE, load DOUBLE) TIMESTAMP(ts) PARTITION BY DAY""",
    """INSERT INTO sites VALUES (now(), 'London', 51.5, -0.12, 40), (now(), 'New York', 40.7, -74.0, 75),
         (now(), 'Tokyo', 35.7, 139.7, 20), (now(), 'Singapore', 1.35, 103.8, 55)""",
    """CREATE TABLE limits (ts TIMESTAMP, desk SYMBOL, used DOUBLE, lim DOUBLE) TIMESTAMP(ts) PARTITION BY DAY""",
    """INSERT INTO limits VALUES (now(), 'rates', 70, 100), (now(), 'fx', 95, 100), (now(), 'equities', 40, 80)""",
    # a KX TreeView's id/parent rows: desks, their books, the books' instruments
    """CREATE TABLE booktree (ts TIMESTAMP, id SYMBOL, parent SYMBOL, text VARCHAR) TIMESTAMP(ts) PARTITION BY DAY""",
    """INSERT INTO booktree VALUES
         (now(), 'D1', '', 'Rates'), (now(), 'D2', '', 'Equities'),
         (now(), 'B1', 'D1', 'Gilts'), (now(), 'B2', 'D1', 'Swaps'), (now(), 'B3', 'D2', 'US cash'),
         (now(), 'I1', 'B1', 'UKT 4 1/4 32'), (now(), 'I2', 'B1', 'UKT 1 1/2 47'), (now(), 'I3', 'B2', 'GBP 10Y'),
         (now(), 'I4', 'B3', 'ZION'), (now(), 'I5', 'B3', 'ZTS'), (now(), 'I6', 'B3', 'ZM')""",
]

for s in STMTS:
    q = urllib.parse.urlencode({"query": s})
    with urllib.request.urlopen(f"http://{HOST}/exec?{q}", timeout=60) as r:
        body = json.loads(r.read())
    print(s.split()[0], s.split()[1] if len(s.split()) > 1 else "", "->", body.get("ddl") or body.get("dml") or body)
for t in ("trade", "quote", "flows", "edges", "sites", "limits", "booktree"):
    q = urllib.parse.urlencode({"query": f"SELECT count() FROM {t}"})
    with urllib.request.urlopen(f"http://{HOST}/exec?{q}", timeout=60) as r:
        print(t, json.loads(r.read())["dataset"][0][0])
