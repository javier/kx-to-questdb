---
name: replay
description: Replace the kdb+ tickerplant path - replay a window of exported ticks through QWP into live tables, as feed handlers would publish them, add materialized views for RDB-side state, and verify the live tables match history row by row. Part of a kdb+ to QuestDB migration.
argument-hint: "<tables> <from> <to>"
---

# Tickerplant replacement and replay check

| kdb+ | QuestDB |
|---|---|
| feed handler calling `.u.upd` | QWP sender (`ws::addr=host:9000;`) in the feed handler, one row per tick |
| tickerplant log | WAL, durable on commit and replayed on restart |
| RDB tables | the same tables; the latest partition is queryable as data lands |
| RDB or CEP state (bars, last quote) | materialized views: `SAMPLE BY` rollups, `EXPIRE ROWS KEEP LATEST ON ts PARTITION BY sym` |
| end of day write-down | nothing: partitions roll by timestamp, `TTL` handles retention |

## Run

```
kdbmig run replay --manifest manifest.json --tables trade,quote --from 2026-07-01T09:30 --to 2026-07-01T10:00 [--views views.sql] [--speed 0]
```

It creates `rt_<table>` with `CREATE TABLE ... (LIKE <table>)`, merges the
ticks of all tables by designated timestamp (ties keep export order),
sends them over QWP, then compares each live table with the loaded history
for the same window, row by row and in order. `RESULT OK` means a feed
handler publishing over QWP produces exactly what the bulk load produced.
`--speed N` paces at N x real time for a live demo; `--rebase-now` shifts
ticks to the current time (no comparison).

## Views

Ask the user what their RDB or CEP processes compute in real time (bars,
last value per key, running VWAP) and write those as materialized views in
`views.sql`, using `{prefix}` for the live table prefix:

```sql
CREATE MATERIALIZED VIEW {prefix}bars_1m AS (
  SELECT time, sym, first(price) open, max(price) high, min(price) low,
         last(price) close, sum(size::double) volume
  FROM {prefix}trade SAMPLE BY 1m) PARTITION BY DAY;
CREATE MATERIALIZED VIEW {prefix}last_quote AS (
  SELECT time, sym, bid, ask FROM {prefix}quote
) EXPIRE ROWS KEEP LATEST ON time PARTITION BY sym;
```

Check view syntax with the `questdb` skill. Real-time q logic that is not
SQL-shaped (custom CEP in the RDB) needs a rewrite in the feed handler or a
client; list it for the user.

For production feed handlers, point them at the QuestDB client for their
language (QWP); the replay script is the reference for column conversions
from q types.
