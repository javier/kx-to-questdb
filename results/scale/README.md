# Scale check

The generic pipeline (assess, stage, load, verify_load) on NYSE TAQ
`SIZE=small`, one day (2026-07-01, symbols X to Z), and the client-side
cost of a capture export page. These are timings of this plugin's own steps
on one small machine, to find what breaks or slows down at size. They are
not database benchmarks and are not compared with anything.

## Setup

- One 4 vCPU, 16 GiB cloud VM with gp3 storage; QuestDB in Docker
  (`questdb/questdb:latest`) on the same host, default configuration.
- Data: the NYSE daily TAQ sample through the download script of
  [NYSETAQBenchmarks](https://github.com/KxSystems/NYSETAQBenchmarks)
  (Apache 2.0). After the test-symbol filter: 104,291,293 quotes (413
  symbols), 3,458,057 trades, 411 master rows. PSVs 8.9 GB, Parquet 3.7 GB.
- Tables loaded as `sm_quote`, `sm_trade`, `sm_master`, `sm_exnames`
  (DAY partitions, posting index on `sym`, as `examples/taq/overrides.json`).

Scripts: `scale-run.sh` (download, convert, assess, stage, load, verify,
each under `/usr/bin/time -v`), `scale-finish.sh` (waits for WAL apply by
polling `wal_tables()`, then verify_load), `stream_convert.py`,
`bench_decode.py`, and `scale-timeorder.sh` (the quote load again after the
fixes). Logs and outputs in `logs/`.

## Results

| Step | Wall time | Peak RSS | Notes |
|---|---|---|---|
| download | 4459 s | 13 MB | network bound: the 3 GB gzip of the full-market trade file |
| convert (KX converter) | killed after 39 s | 14.9 GB | out of memory, see below |
| convert (streaming) | 132 s | 5.0 GB | `stream_convert.py` |
| assess | 3 s | 0.6 GB | |
| stage | 1 s | 0.5 GB | |
| load, sm_trade | 17.4 s | | 3.46 M rows, one file |
| load, sm_quote | 37.8 min until WAL applied | | 104.3 M rows, 20 files; load.py itself failed, see below |
| verify_load | 55 s | 1.8 GB | all four tables OK, every column |

Client-side cost of one capture export page (decode the IPC response,
`to_arrow`, write Parquet), one worker, on a laptop, TAQ-like 12-column
quote pages (`bench_decode.py`, `logs/bench_decode-local.tsv`):

| Page rows | IPC MB | decode | to_arrow | Parquet write | rows/s | IPC MB/s |
|---|---|---|---|---|---|---|
| 100,000 | 6.1 | 0.036 s | 0.010 s | 0.042 s | 1.1 M | 69 |
| 1,000,000 | 60.7 | 0.356 s | 0.105 s | 0.259 s | 1.4 M | 84 |

Decoding takes about half the time, mostly symbol columns (one Python
string per item). A capture export is therefore bound by kdb+ and the
network rather than by the client until about 1 M rows/s per worker.

## After the fixes

Both findings below were fixed in the plugin, and the quote load was run
again on the same machine and data (`scale-timeorder.sh`, logs in
`logs/timeorder*`):

| Step | Wall time | Peak RSS | Notes |
|---|---|---|---|
| assess | 3 s | 0.6 GB | marks sm_quote for time order (sym-sorted, 104 M rows on the date) |
| stage | 97 s | 7.8 GB | each date rewritten in time order through hourly buckets on disk (2.3 GB staged) |
| load, sm_quote | 111 s | | 104.3 M rows, 20 files, until WAL applied; load.py now polls `wal_tables()` |

Loading in time order took 111 s where the sym-major load took 37.8
minutes; with the staging, 208 s in all. The order of rows with equal
timestamps is the export's, as before (a stable sort).

## Findings

1. **load.py reports a failure on a large table that is loading fine.**
   *Fixed: `wait_wal` polls `wal_tables()`.*
   `kdbmig.qdb.wait_wal` runs `SELECT wait_wal_table(...)` as one request;
   QuestDB's default query timeout (60 s) aborts it while WAL apply is
   still running (`timeout, query aborted [... timeout=60000ms]`). The rows
   kept arriving; verify_load later passed. Fix: poll `wal_tables()` until
   `writerTxn = sequencerTxn` (as `scale-finish.sh` does), or raise the
   timeout for that call.
2. **Sym-major source order makes WAL apply slow.** *Fixed: stage rewrites
   such exports in time order (see above).* The export is sorted
   by `sym, time` (a parted HDB), so each of the 20 files spans the whole
   day and every commit is out of order across the single DAY partition.
   Apply took about 50 s per transaction near the end, 38 minutes for
   104 M rows, against 17 s for 3.5 M trades in one file. This is the
   likely cause, not yet measured against an alternative; worth trying:
   load in time order (ORDER BY the designated timestamp in the INSERT
   SELECT, which changes the arrival order of ties across symbols) or a
   finer partitioning during the load.
3. **KX's Parquet converter needs RAM larger than the largest PSV.** It
   reads a whole quote file (7.9 GB for letter X) and was killed at
   14.9 GB. `stream_convert.py` reads the PSV in 5 M-row chunks with the
   same converter functions; row groups are then not one per symbol,
   which this pipeline does not rely on. This concerns test data
   preparation only, not the plugin.

Not run: the query harness, since reference outputs exist only for
`SIZE=tiny`.
