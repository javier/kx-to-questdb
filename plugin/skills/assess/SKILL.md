---
name: assess
description: Assess a kdb+ export (Parquet or q CSV files plus `meta` output) and plan its QuestDB schema - types, designated timestamp, partitioning, indexes, restaging. First step of a kdb+ to QuestDB migration.
argument-hint: "<export dir> [migration dir]"
---

# Assess a kdb+ export

Questions to the user: only those in `../migrate/QUESTIONS.md`, each
started with its ID and wording there ("C4. Where does the list of
q queries come from?"), and only when you cannot work out the answer.

## What the export must look like

One entry per kdb+ table, inside QuestDB's `copy_root`:

- `<table>/` with Parquet or q CSV files. A path part `date=2026-07-01`,
  `2026.07.01` or `2026-07-01` gives each file its partition date, as in a
  kdb+ HDB. Time of day columns (q timespan, time, minute, second) are
  combined with it into timestamps.
- `<table>.parquet` or `<table>.csv` for a single file.

Plus `meta/<table>.csv` for every table. The capture step
(`/kdb-to-questdb:capture`) produces both the export and the meta, over IPC
or with one command on the kdb+ host. Without meta, q types are inferred
from Arrow types or q text, and attributes (`p#`, `g#`) are unknown, so no
index is planned. Prefer Parquet (capture over IPC, or the customer's own
Parquet export) for tables whose strings contain newlines, quotes or other
free text: CSV with quotes or line breaks inside values is fragile for any
reader. kdb+-loadable CSV writes
booleans as `1`/`0` (as KX's NYSETAQBenchmarks notes); without meta, a
column of only 0 and 1 is read as boolean.

## Run

From the migration directory (create it and kdbmig.json first, see the
migrate skill):

```
kdbmig run assess --source <export dir> --copy-root <copy_root> --meta <meta dir> --out . [--overrides overrides.json] [--date YYYY-MM-DD] [--live trade,quote]
```

`--date` sets the date for tables that have time of day columns but no
partition date (an in-memory table saved on its own).

The script writes `manifest.json` and `assessment.md`. With a remote runner,
fetch `assessment.md` and `manifest.json` back to read them.

## Review with the user

Read `assessment.md` and bring these to the user as decisions, with the
script's choice as the default:

- Designated timestamp per table. A table with no time column of its own
  (reference data, dictionaries, state tables) gets `as_of`, the load time,
  marked `(added)`: every table is then WAL and partitioned, as QuestDB
  recommends. Ask whether the table has a key (`sym` for instruments, `user`
  for accounts); if so, propose `"dedup_keys": ["as_of", "<key>"]` so
  reloading a snapshot replaces its rows. A plain table without a designated
  timestamp only on the user's explicit request (`"designated": "none"`),
  with the reason recorded: QuestDB discourages it.
- DEDUP compared with q. q's `upsert` replaces rows by key only on a keyed
  table (`([k:...] ...)`); on an unkeyed table it appends, like `insert`,
  so a job run twice for a date leaves its rows twice. DEDUP keys on a
  table that is unkeyed in q change that: a rerun replaces. Usually wanted
  (an idempotent rerun), but say so when you propose it, record it in the
  journal as a deliberate difference from q, and expect a validation that
  runs the job twice to differ by design. Check `meta` or the table's
  definition for keys; do not assume `upsert` means replace.
- Export not sorted by the designated timestamp (usually `p#sym` HDBs):
  translations will need `ORDER BY sym, time` where q returns table order.
  Confirm the export's order is the order of the tables the q queries run
  against: an export can be re-sorted (the KX TAQ Parquet is sym-sorted,
  while the benchmark's q tables are time-sorted in memory). Record the
  answer in STATUS.md for the translator. When such a table has 5M rows
  or more on a date, assess marks it `time order`: stage rewrites each
  date sorted by time (stable, so rows with equal timestamps keep the
  export's order), because loading sym-sorted files makes QuestDB merge
  every file into the whole day (TAQ small: 104M quotes in 20 files took
  38 minutes to apply). It costs the table's size again in staging disk;
  `"time_order": false` in overrides.json turns it off, `true` forces it.
- `SYMBOL` vs `VARCHAR` for high-cardinality q symbols.
- Columns loaded as a wider type because QuestDB cannot hold the q null
  (short with nulls becomes INT; booleans and bytes have no null).
- PARTITION BY choice (rows per day rule from the QuestDB skill); a customer
  may prefer DAY to mirror the HDB for retention. Before this, ask which
  tables a tickerplant publishes (the bridge will write them during the
  parallel run) and pass them as `--live trade,quote` (or `"live": true` in
  overrides.json): those get DAY at most, whatever the volume, because a
  refill after a bridge outage drops and reloads one day partition, and a
  tickerplant's rows have no unique key that DEDUP could use to merge an
  overlap instead.
- Columns in meta but not in the export (the HDB `date` is virtual and is
  expected), and any "no rule" notes.
- Restaging (guid, nullable small ints, integer lists, q CSV): doubles the
  disk for those tables until the load is done.

Record decisions in `overrides.json` and rerun assess:

```json
{"tables": {
  "trade": {"designated": "time", "partition_by": "DAY",
            "columns": {"orderId": {"target": "VARCHAR", "conv": "copy"}}},
  "audit": {"skip": true}}}
```

Do not edit manifest.json by hand: it is regenerated. Assess journals
overrides.json with each table's plan; also record each decision as the
user's, with their reason, so the log says who chose what:

```
kdbmig journal add --step assess --actor user --subject table:trade \
  --action "PARTITION BY DAY" --note "mirrors the HDB's retention by day"
```
