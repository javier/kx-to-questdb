---
name: replay
description: Replace the kdb+ tickerplant path - replay a window of exported ticks through QWP into live tables, as feed handlers would publish them, add materialized views for RDB-side state, and verify the live tables match history row by row; then run QuestDB in parallel with kdb+ by subscribing a bridge to the live tickerplant, and refill days it missed. Part of a kdb+ to QuestDB migration.
argument-hint: "<tables> <from> <to>"
---

# Tickerplant replacement and replay check

Questions to the user: only those in `../migrate/QUESTIONS.md`, each
started with its ID and wording there ("C4. Where does the list of
q queries come from?"), and only when you cannot work out the answer.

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

It creates `kdbmig_rt_<table>` (a scratch name: `cleanup` drops it, `schema.sql` leaves it out) with `CREATE TABLE ... (LIKE <table>)`, merges the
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
         last(price) close, sum(size) volume
  FROM {prefix}trade SAMPLE BY 1m) PARTITION BY DAY;
CREATE MATERIALIZED VIEW {prefix}last_quote AS (
  SELECT time, sym, bid, ask FROM {prefix}quote
) EXPIRE ROWS KEEP LATEST ON time PARTITION BY sym;
```

Check view syntax with the `questdb` skill. Real-time q logic that is not
SQL-shaped (custom CEP in the RDB) needs a rewrite in the feed handler or a
client; list it for the user.

Check every view against its query on the history, both ways, for the same
window: `SELECT ... FROM view EXCEPT <query>` and `<query> EXCEPT SELECT
... FROM view` must both count 0 (one direction alone proves only that no
row is wrong, not that none is missing). For a latest-per-key view the
query is `... LATEST ON time PARTITION BY sym`, not just the base table: a
membership check would pass with any rows. Then create the same views on
the real tables for production (`views.sql` with an empty prefix, a name
without `kdbmig_`), check them the same way, and journal both checks.

For production feed handlers, point them at the QuestDB client for their
language (QWP); the replay script is the reference for column conversions
from q types.

## Parallel run: the bridge

Before switching feed handlers over, run QuestDB alongside kdb+ on the live
feed. `bridge.py` subscribes to the customer's tickerplant like an RDB
(`.u.sub`, then the tickerplant's `upd` calls) and writes every update into
the loaded tables over QWP, converted with the manifest's rules, so today
lands next to the history:

```
kdbmig run bridge --tp tphost:5010 --manifest manifest.json [--tables trade,quote] [--syms ...] \
  [--catch-up-from rdbhost:5011]
```

- It is one more subscriber: agree it with the tickerplant's owner (it
  receives everything the RDB receives; `--syms` narrows it), and run it as
  a service on a host near QuestDB.
- Started from this session, it is a child of this session: when Claude
  Code exits (`/exit`, a restart to add a variable, a closed terminal), the
  bridge is stopped and QuestDB falls behind until it is restarted. For a
  parallel run longer than this session, give the user the command to run
  it themselves, detached (`nohup kdbmig run bridge ... > bridge.log 2>&1 &`
  in the migration directory, or under their service manager), and say so
  before any step that ends the session. After a session restart, check the
  state file: `clean_stop: true` with an old last row means it was stopped
  with the session; restart it with `--catch-up-from`.
- Timestamps are `.u.d` plus the `time` column (the tickerplant's time of
  day), as the HDB stores them, so live rows equal what a load of that day
  gives. End of day (`.u.end`) moves to the next date; nothing else to do.
- A subscriber only receives what is published after it subscribes. When
  the day is already under way (any start after the open, and every
  restart), ask for the RDB's host and port and pass `--catch-up-from`: the
  bridge subscribes, fetches from the RDB the rows newer than the newest
  one QuestDB holds for today, and skips live rows the catch-up already
  wrote, so QuestDB has every row once. Any process holding today's tables
  works (a tickerplant that keeps rows, a chained tickerplant).
- Without a catch-up source it says exactly what QuestDB lacks: "complete
  for <day> from <time> on" at the first live row, or, on a restart, the
  gap since the newest row QuestDB holds (read from QuestDB, not from the
  state file). Tell the user, and journal it.
- `bridge_state.json` holds, per day and table, `coverage` (where QuestDB
  is complete from, and the gaps), the day's counters (kept across
  restarts) and the bridge's `pid`. Give it to the shadow comparison
  (`--bridge-state`), so windows QuestDB does not fully hold are not
  compared.
- Stop it with SIGTERM (or Ctrl+C) to the `pid` in the state file: it
  flushes, writes `clean_stop: true` and prints `bridge: stopped` with the
  day's totals. Not the `kdbmig` or `uv` wrapper around it, and not SIGKILL,
  which stops it mid-batch (the next start reports the gap from QuestDB's
  newest row).

Refill a day the bridge missed, once that day is in the HDB (tables
partitioned by day):

```
kdbmig run capture export --kdb hdbhost:5012 --tables trade --partitions 2026.07.02 --out <copy_root>/refill
# in QuestDB: ALTER TABLE trade DROP PARTITION LIST '2026-07-02';
kdbmig run assess --source <copy_root>/refill --copy-root <copy_root> --meta meta --overrides overrides.json --out refill
kdbmig run stage --manifest refill/manifest.json
kdbmig run load --manifest refill/manifest.json --append
kdbmig run verify_load --manifest refill/manifest.json --dates 2026-07-02
```

`--dates` compares the refilled day only, on both sides; without it the
one-day export is compared with the whole table and fails by construction.

Dropping a partition invalidates every materialized view on that table
(`invalidation_reason` "drop partition operation"), and an invalid view
stays invalid. Before the drop, tell the user which views will need a full
rebuild. After the load, rebuild each view on the refilled tables and check
that they are all valid again:

```
kdbmig run qsql "SELECT view_name, base_table_name FROM materialized_views()"
kdbmig run qsql "REFRESH MATERIALIZED VIEW trade_bars_1m FULL"   # one per view on trade, quote, ...
kdbmig run qsql "SELECT view_name, view_status, invalidation_reason FROM materialized_views()"
```

A full refresh recomputes the view from all of its base table, so on a
large table it takes a while: wait until `view_status` is `valid` for
every view, then run the view checks again (both directions).

For tables partitioned by week or coarser, dropping the partition removes
other days too: export and reload the whole partition instead. Journal the
refill (`kdbmig journal add --step replay --actor agent --subject table:trade
--action "refilled 2026-07-02" --note "<why>"`).
