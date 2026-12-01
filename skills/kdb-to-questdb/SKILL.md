---
name: kdb-to-questdb
description: Migrate kdb+/q systems to QuestDB. Use when translating q or qsql queries to QuestDB SQL, mapping kdb+ schemas and types, moving HDB/RDB data into QuestDB, replacing tickerplant and feed handler plumbing with QWP ingestion, or validating that translated queries return the same results as kdb+.
---

# kdb+ to QuestDB

Status: work in progress. Sections marked "validated" are backed by the
shadow harness over the NYSE TAQ benchmark (84 queries); the rest is
reasoned from documentation and must be checked against real output.

Load the `questdb` skill too: it holds QuestDB SQL syntax and its traps. This
skill covers only what is specific to coming from kdb+.

## Working rules

- Never let the model move data. Exports, loads and comparisons are
  deterministic scripts; the model writes and reviews them.
- Every translated query is validated by running it on both systems and
  diffing results (row count, column names, values with float tolerance,
  order where the q result has one). A translation is not done until the
  diff passes.
- Keep q column names. q users and dashboards refer to them.

## Type mapping

| q type | char | QuestDB | Notes |
|---|---|---|---|
| boolean | b | BOOLEAN | Not nullable in either system. |
| guid | g | UUID | |
| byte | x | SHORT | q byte is unsigned 0-255; QuestDB BYTE is signed. |
| short | h | SHORT | QuestDB SHORT has no null; q `0Nh` becomes -32768. Use INT if nulls matter. |
| int | i | INT | Null is min int in both. |
| long | j | LONG | Null is min long in both. |
| real | e | FLOAT | Keep FLOAT so sums and comparisons match q's float32 results. |
| float | f | DOUBLE | |
| char | c | SYMBOL (codes like `ex`, `cond`) or CHAR | q's char null is a space `" "`, not a null. |
| symbol | s | SYMBOL for repeated values, VARCHAR for near-unique ones | |
| string | C | VARCHAR | |
| timestamp | p | TIMESTAMP_NS | q epoch is 2000.01.01; exporters must convert. |
| date | d | DATE or the partition column | In an HDB the date is the partition, not a column. |
| timespan | n | TIMESTAMP_NS when it is a time of day in a dated partition (date + timespan), else LONG nanoseconds | |
| time / second / minute | t / v / u | INT (ms, s, min of day) or fold into a TIMESTAMP_NS | |
| month | m | DATE (first of month) | |
| enumerated sym | | SYMBOL | |
| nested numeric lists | | DOUBLE[] / DOUBLE[][] | e.g. order book levels. |

## Schema and load (validated on TAQ)

- The designated timestamp is the q time column combined with the partition
  date (`date + time` as TIMESTAMP_NS). Keep the q column name (`time`) so
  translated queries read like the originals.
- Partition by DAY to mirror a date-partitioned HDB unless volumes say
  otherwise (30 to 80M rows per partition is the QuestDB sweet spot).
- Bulk load history from Parquet with server-side SQL:
  `INSERT INTO t SELECT ... FROM read_parquet('path')`, in the source row
  order. Live data goes through QWP clients.
- Row order: QuestDB returns rows by designated timestamp, ties in arrival
  order. Loading in kdb's table order reproduces a time-sorted kdb table
  exactly (validated on 759,435 trades, query 3). kdb HDBs are often sorted
  `sym, time` (`p#sym`): there, a plain q select returns sym-major order and
  the translation needs `ORDER BY sym, time`.
- Attributes: `g#sym` / `p#sym` map to a posting index on the SYMBOL column
  (`sym SYMBOL INDEX TYPE POSTING`). Covering columns (`INCLUDE (...)`) are a
  per-workload decision: they only engage with a symbol filter, some
  aggregation paths get slower, and `/*+ no_covering */` or
  `/*+ no_index */` hints opt out. Check with `EXPLAIN`.
- Lookup dictionaries (`ex -> name`, bucket name -> time of day) become small
  tables. A sorted dictionary used with `bin` becomes a table with a
  designated timestamp so the lookup is an `ASOF JOIN`.

## Query mapping

To be filled from harness evidence. See `translations/` and
`PROGRESS.md` in the repo for the current pass rate and failure classes.

## Architecture

| kdb+ component | QuestDB replacement |
|---|---|
| Feed handler publishing to the tickerplant (`.u.upd`) | QWP sender in the feed handler (`ws::addr=host:9000;`), one row per tick |
| Tickerplant and its log | QuestDB WAL: durable on commit, replayed on restart |
| RDB (today in memory) | The same table; the active partition is queryable as data lands |
| HDB (date partitions on disk) | Partitions of the same table; older ones can be converted to Parquet |
| End of day rollover and sort | Not needed: partitions roll by timestamp; `TTL` handles retention |
| Gateway routing RDB vs HDB | Not needed: one table spans today and history |
| Real time subscribers (chained tickerplants, CEP) | Materialized views (`SAMPLE BY` rollups, latest-per-key with `EXPIRE ROWS`) and client polling; live views for rolling window functions |
| q analytics in the process | SQL; q code that is business logic needs a rewrite in the client language |
