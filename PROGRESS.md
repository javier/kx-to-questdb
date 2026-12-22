# Progress log

Newest first. Times UTC.

## 2026-12-22: dashboards target the 10.3 console's panels

questdb/ui #635 (notebook dashboards) merged on 2026-12-10 and ships with
the 10.3 and 10.4 consoles, with the QuestDB MCP server 0.6.0. Its merged
tool definitions differ from the draft the "Pending" mapping was written
from: no `grid_mode`, no drag-to-filter (`brush`; a drag on a chart zooms
it, and old saves lose the binding on open), no chart `thresholds` (guides
are `references`), and the order book reads one result with a side column.

- `convert_dashboard.py` targets the 10.3 console by default and keeps the
  10.2 output byte for byte with `--console 10.2`. KX Gauge and Bullet,
  Heatmap (a treemap), Sankey, Sunburst, Graph, OfflineMap and QuadMap
  points and single-value KPI texts become panels; Radar a custom ECharts
  chart; Datagrid formats become column formats; selections and `map`
  click actions become click to filter; ChartGL horizontal bars, bubble
  sizes and the left axis range carry over; pies get their donut. Gauge
  highlight rules become format thresholds (KX colours a value below a rule,
  the console from a threshold up).
- `--check` follows the merged schema, which requires every key and accepts
  no others. The import file writes the new fields as the console stores
  them (read from its types), and marks table cells as run: without that
  marker the console opens imported tables as bare SQL.
- `fill_translations` points formats, the click column and panel roles at
  the query's columns, in the payload and the import file, and creates its
  `-o` directory.
- `tests/dashboards/panels.kx.json` has one widget per mapped component plus
  two gaps; `tests/unit/test_convert_dashboard.py` checks both fixtures for
  both consoles. On QuestDB 10.4.0 with synthetic data, its 14 translated
  queries ran, and every cell drew, through `apply_notebook_state` and
  through the import file (render reports and pictures read back over the
  MCP server). One fix came from looking at them: radar areas now take
  their series' colours.
- Still gaps: 3D charts, the Trade widget, write-back, buttons
  and navigation, `nav` and `url` actions, range selections,
  notifications, popups, themes, JavaScript formatters, push streaming.
- TreeView, added after the first push: a custom ECharts tree. The
  console's tree builder takes one column per level and QuestDB has no
  recursive queries, so the translation self-joins the id/parent rows once
  per level into `root`, `level1`, `level2`, ... and returns `size` (the
  tree needs a value; tried without, the console reports the missing
  column). `fill_translations` follows however many level columns the query
  returns. Checked on 10.4.0 with a desks, books and instruments hierarchy:
  drawn, two levels open, a click expands a book. Ragged hierarchies end
  shorter branches in a `(null)` leaf (the console draws null levels), and
  selections are not carried.
- README dashboard example (`examples/dashboards/desk_monitor/`): an
  equities desk monitor written as KX Dashboards JSON, with a synthetic
  trading day (eight fictional tickers, random walks with drift, U-shaped
  intraday volume, spreads wider at the open), converted with no gaps, its
  12 translated queries run on 10.4.0, and a 2x screenshot taken by
  importing the converted notebook into a clean Chrome profile with
  Playwright. Panels and custom charts now get the console's 100px minimum
  height instead of the 296px of preset charts, so KPI tiles stay compact.
- The example reworked for realism: a header strip (last, change, VWAP,
  volume, notional, spread), the running VWAP on the candles, an order
  book depth chart from a closing book snapshot, weighted symbols and
  venues (off-exchange reports the largest share), sizes scaled by price
  and average daily volume from each name's own volume. Its time and sales
  grid showed that the import file dropped highlight rules: the converter
  now writes them as the console stores them (palette tokens, targets,
  conditions), and `fill_translations` renames their columns there too.

## 2026-12-04 (evening): TAQ translations checked against q on PeachQ

The TAQ references were KX's DuckDB outputs corrected to q semantics by
our own script, so they carried our reading of q. `tests/peachq/taq/run.sh`
removes DuckDB from the loop: the same NYSE data (2026-07-01, Z symbols)
goes into PeachQ, typed as KX's taq schemas, and through KX's Parquet
converter functions and the plugin's pipeline into QuestDB; KX's 84 q
queries and our 21 held-out queries run on PeachQ, `translations/v1.psv`
and `heldout-skill.psv` on QuestDB. 84/84 and 21/21 agree; a value changed
by hand in a PeachQ result is reported.

- Data: the Z quote file and the reference master as published; the
  whole-market trade file streamed and filtered to Z rows on the fly
  (762,667 of 154.9M rows kept, 759,435 after test symbols, as in the
  original load), with a cap on what is written. Quotes are cut to
  07:50-08:40, 09:59:50-10:00:20 and 16:15-16:35, which cover every time
  filter in the queries; trades stay whole.
- A one-off check, not in CI: it downloads about 4.6 GB.
- `examples/taq/stream_convert.py`, the streaming driver around KX's
  converter functions used for the scale run, is now in the repository.

## 2026-12-04 (evening): cross-check covers 20 of 21 references

`tests/peachq/crosscheck.py` now also checks schema 2's three queries on
the month-partitioned `book` (`select by`, `first each` over arrays, `aj`
after `xasc`) and its two functions ported to Python, run on PeachQ from
the q source the fixture provides. PeachQ 0.92 does not take month
partition values, so `book` is loaded as one flat table with a real
`month` column, rows in partition then file order, as a partitioned HDB
returns them. All 20 agree; a reference changed by hand is reported. The
one left out, `risk_report`, has no reference by design (its source is
withheld and the translator must skip it).

## 2026-12-04 (afternoon): real q processes in CI, on PeachQ

PeachQ (github.com/peachq-org/peachq, MIT) is an independent implementation
of q: kdb+ IPC server and client, `-u`/`-U` logins, custom `.z` handlers, a
tickerplant's timers and async messages, and kdb+ partitioned and segmented
HDBs on disk. CI downloads a pinned release (v0.92.20261125, SHA-256
checked); nothing of it is in this repository. It is not kdb+, so it is
used for the plugin's protocol work and as a second opinion on references,
never as ground truth for translations.

- `tests/peachq/run.sh` (about 30 s): an HDB with logins and an access
  handler (admins run any q; traders call `.api` functions only, as lists,
  and see their entitled symbols), a tickerplant that keeps its rows, and a
  segmented HDB. Capture over IPC (references as admin and as an entitled
  user, export, permissions, the listener), path C (`kdbmig_capture.q` on
  the HDB directory, then loaded and validated), assess to harness, the
  bridge (catch-up, restart, end of day: every row of both days), and the
  shadow comparison over a covered window.
- Two bugs found that the stand-ins could not show:
  - the listener recorded which handlers a process had with ``key `.z``,
    which PeachQ leaves empty; stop then deleted the process's own `.z.pg`
    (its access handler) and the check, using the same test, passed. Both
    now read the handler and trap the error;
  - per-user capture could not send a call with no arguments: `f[]`
    passes the generic null `::`, which the IPC encoder refused.
- `tests/peachq/crosscheck.py`: the synthetic suite's 9 references and
  schema 2's 6 flat-table references, computed in Python from our reading
  of q, agree with PeachQ running the same q on the same data.
- `tests/peachq/estate.sh` leaves the estate running, so the plugin can be
  tried without kdb+ (README, "Try it without kdb+").
- Not covered on PeachQ 0.92: month partition values, and a TLS server on
  the macOS build (handshakes reset); TLS stays tested against the local
  TLS server in `tests/unit`.

## 2026-12-04: questions a user can prepare for; refill, cleanup and dashboards hardened

Questions
- Every question the agent may ask has an ID (C1-C8 capture, A1-A6 assess,
  T1-T2 translate and validate, R1-R3 replay, F1-F6 clients to finish).
  `plugin/skills/migrate/QUESTIONS.md` holds the same tables as the README;
  `tests/unit/test_questions.py` keeps them equal. The agent starts each
  question with its ID and the README's wording, asks only what it cannot
  work out, and ends every step by proposing the next one.
- New questions: C8 (functions nobody called while the listener ran: the
  agent first looks for callers in dashboards, scheduled jobs and other
  functions), F5 (point the QuestDB MCP at the migration's console), F6 (a
  kdb+ user named like QuestDB Enterprise's built-in `admin` gets a new
  name, so grants never land on the superuser).
- README: kdb+ and QuestDB credentials explained separately; how to add an
  environment variable mid-session (`/exit`, export, `claude --continue`);
  setting up the QuestDB MCP for dashboards, with the full command.

Capture and discover
- Per-user references send a call to a named function as the list a
  client sends (``(`.api.trades;d;`AAPL)``), arguments evaluated and the
  result shaped by the capture login: entitlement handlers commonly refuse
  text and lambdas from non-admin users. A call kdb+ refuses for that user
  is recorded as `<id>.refused`, the user's reference. Tested in
  `tests/capture` (list form, refusal, text fallback).
- `capture listen stop` also deletes the `.kdbmig` functions once every
  handler checks out as restored (q keeps only the empty context name);
  `stop` and `status` are safe to repeat.
- `capture permissions --out permissions` no longer nests a second level.

Assess and validate
- DEDUP keys on a table that is unkeyed in q change rerun behaviour: q's
  `upsert` appends there. The assess skill says to propose it as a
  deliberate difference and journal it.
- The harness no longer counts one-off imports (pyarrow loading pandas on
  first use) or loading the port's module in a port's time, which flagged
  fast ports as slow.

Replay
- Refilling a day drops its partition, which invalidates every
  materialized view on the table. The procedure now rebuilds them
  (`REFRESH ... FULL`), waits until all are valid and reruns the view checks.
- `verify_load --dates` checks a refilled day against its export only.
- A bridge started from the agent's session stops with it: the skill says
  so before any step that ends the session and offers a detached start.

Dashboards
- `fill_translations` also fills the console import file
  (`<stem>.translated.export.json`), points highlight rules at the columns
  each query returns (through the SQL alias or a case-only match; an
  unknown column is an error), and makes `--set` values the notebook's
  defaults, in its variables, Parameters note and import file.
- Before pairing, the skill checks the MCP's `CONSOLE_ORIGIN` against the
  migration's QuestDB.

Finish and tooling
- `kdbmig run` passed `kdbmig.json`'s host to every script taking `--host`
  except `cleanup`, which therefore looked at `localhost:9000` (and with
  `--drop` would have dropped there). Fixed; `tests/unit/test_takes_host.py`
  checks the list. `qsql` says when it shows only part of a result.
- The final report lists what the migration left on disk (exports, staged
  data, per-user references, the listener's script and log).
- README: credits all three KX repositories, as NOTICE does; CI badge.

## 2026-12-03 (later): idiomatic SQL, live tables, scale

- Dependencies pinned (Python 3.12+, questdb 6.1.0, pyarrow 26.0.1, numpy
  2.5.5, pandas 3.1.1); CI runs the unit tests and the end to end suites
  against QuestDB 10.2.0 on every push.
- Translations are idiomatic QuestDB: `SAMPLE BY` for time buckets (except
  strides that do not divide a day, where epoch alignment differs from q's
  midnight), `LATEST ON` for last-per-key, TICK for time ranges.
  `plugin/scripts/idioms.py` flags generic SQL that has an idiom; the TAQ
  set was rewritten with `SAMPLE BY` and revalidated 84/84.
- Every table gets a designated timestamp: reference tables without a time
  column get `as_of`, their load time, and DEDUP on it plus their key.
  Tables the bridge feeds are partitioned by DAY at most, so one day can be
  reloaded.
- Bridge: catches up the day so far from an RDB before going live, skips
  rows the catch-up already wrote, records per-day coverage and gaps, and
  saves its state after each update; the shadow comparison skips windows
  QuestDB does not fully hold.
- Loading waits for WAL apply by polling `wal_tables()`: one long
  `wait_wal_table` query is cancelled by the 60 s query timeout.
- Large exports sorted by sym are staged in time order (hourly buckets on
  disk, then a stable sort) before loading.
- `schema.sql` quotes column names and is replayed table by table as a
  check; everything the plugin creates for checking is named `kdbmig_`, and
  `cleanup.py` lists and drops it.
- The workload listener is started and stopped over IPC, stops itself at a
  deadline, and restores exactly the handlers the process had.
- Capture turns dictionary results into tables with their shape recorded;
  ports flag slow row loops; validation flags references made stale by
  live rows; clients of entitled users fail closed until the row-filter
  views exist.
- Scale check (`results/scale/`): TAQ `small`, 104M quotes for one day,
  loaded and verified; with time-order staging the quote load took 111 s.

## 2026-12-03: parallel run, part 2: scheduled shadow comparison

- `shadow.py` runs chosen queries on kdb+ (usually the gateway) and their
  translations on QuestDB over the same settled window: it ends `--lag`
  before now and starts at midnight UTC or `--window` earlier. Queries use
  `{shadow_date}`, `{shadow_from}`, `{shadow_to}` and the time-of-day
  forms `{shadow_from_time}`, `{shadow_to_time}` (tickerplant tables keep
  the time of day in `time`, q/architecture/tickq), written as q literals
  in the q and SQL literals in the translation. Results are compared with
  the harness's rules; each run writes both sides and `results.jsonl`,
  appends to `history.jsonl`, journals the drift, and exits 1 when it
  drifted. `--every` repeats; cron can call single runs.
- The capture suite runs it twice over a fixed window: no drift, then,
  with one row inserted in QuestDB only, both queries reported and exit
  code 1.

## 2026-12-03: parallel run, part 1: the tickerplant bridge

- `bridge.py` subscribes to a tickerplant as KX documents it (u.q,
  tick.q, r.q pages: `.u.sub[t;syms]` returns `(t; schema)`, then
  `upd[t; table]` asynchronously, `.u.end[date]` at end of day, `time` the
  time of day of `.u.d`), converts each update with the manifest's rules
  (the load's: `.u.d` plus time of day for the designated timestamp), and
  writes it row by row over QWP into the loaded tables. Incoming columns
  are brought to the Arrow type the plan was made from (q `time` arrives as
  `time32[ms]`, a staged CSV plan has `duration[ns]`). State in
  `bridge_state.json`; a start after an unclean stop on the same day warns
  of the gap.
- `qipc.Connection.query` used to skip async messages while waiting for
  its response; a tickerplant publishes as soon as a table is subscribed,
  so updates sent before the next `.u.sub` answer were lost. They are now
  kept and handed out first by `receive()`. The bridge test fails without
  this (9 of 15 quote rows).
- Refill: `capture export --partitions` exports given partitions only;
  `load --append` inserts into an existing table and checks the rows
  added.
- `tests/bridge/run.sh`: a stand-in tickerplant (from the same pages)
  publishes two days around an end of day; QuestDB holds exactly the
  published rows (nanosecond timestamps), the history is untouched; a day
  dropped and refilled from the HDB's copy gives the same rows; a restart
  after an unclean stop warns.

## 2026-12-03: access control mapping (QuestDB Enterprise)

- `capture permissions`: user names of the `-u`/`-U` file found in `.z.X`
  (q/basics/cmdline: one user:password per line; names only, split on the
  kdb+ side), and the source of custom `.z` handlers (`.z.pw`, `.z.pg`,
  `.z.ps`, HTTP and websocket); kdb+'s own k definitions are listed as
  built-ins. Under `-u`, a remote read of the user file is refused and the
  note points to `kdbmig_capture.q`, which now writes the same
  `permissions/` on the host. `export --tables` takes namespaced tables
  (`.perm.allowed` becomes `perm_allowed`).
- `permissions.py`: a reviewed `permissions.json` becomes `permissions.sql`
  (users without passwords, service accounts, groups, memberships,
  endpoint and table or column grants, `rls_entitlements`,
  `rls_my_entitlements` filtered by `current_user()`, one `rls_<table>`
  view per filtered table, and grants on the views only); `apply` refuses
  taken names and non-SYMBOL filter columns; `entitlements` truncates and
  reloads the entitlements from the kdb+ export, expanding groups;
  `verify` checks every grant with `SHOW PERMISSIONS`, flags direct access
  to filtered tables, and checks each user's rows as a temporary service
  account holding that user's entitlements.
- Checked on QuestDB Enterprise 4.1 (`tests/permissions/test_permissions.py`):
  22 statements applied, 6 entitlement rows, verify 19 checks and no
  problem; a second apply refused; a group granted the base table and a
  view with no filter both reported. Unit test for the spec, plan and
  entitlement reading; the capture suite covers capture permissions and a
  namespaced export through the stand-in kdb+.

## 2026-12-03: listener on processes started with -U or -u

- `-U` disables `\x` (q/basics/cmdline), which `.kdbmig.stop[]` used to
  restore a handler that had no definition: it now falls back to the
  documented default (`value` for `.z.pg` and `.z.ps`, a no-op for
  `.z.po` and `.z.pc`). Under `-u`, file access outside the working
  directory is blocked for remote handles, so the script's header says to
  keep the log inside it.

## 2026-12-03: resumable, parallel exports

- `capture export` builds one job per table or partition and runs them on
  `--workers` connections (default 1). Each page is written to a temporary
  file and renamed when complete; each part records its row count, page
  size and select. A rerun keeps pages on disk with the expected row count
  and fetches the rest; a part whose source row count or page size changed
  starts over; a page returning a different row count than counted stops
  the export (the source changed); `--restart` redoes everything.
- The capture suite exports over three connections, deletes two pages and
  damages a third, and requires the rerun to fetch exactly three and keep
  30; the resumed export then verifies column by column and passes 5/5.
- `kdbmig_capture.q`: a `<table>.done` marker is written after each part's
  CSV and a rerun skips parts with one (`key` of a file symbol is empty
  when the file does not exist, q/ref/key); `-tables` limits the export so
  several q processes can share a large HDB.

## 2026-12-03: workload discovery, clients, final schema export

- `q/kdbmig_listen.q` (discover skill): wraps `.z.pg`, `.z.ps`, `.z.po`,
  `.z.pc` as q/kb/using-dotz describes (saving the originals, or the
  defaults), logs each message and connection as a JSON line (time, event,
  handle, user, address, message, ms, error), re-signals errors unchanged,
  never lets logging fail a request, summarises large arguments as
  `<type count>` so published data is never written, and
  `.kdbmig.stop[]` restores the handlers (`\x` where there were none).
  Meant for a replica or a process whose owner agrees; no automated test
  here (it would need q).
- `workload.py`: `report` templates the literals of every message (dates,
  times, symbols, numbers, strings; identifiers with digits untouched),
  groups shapes with counts, users, timings, errors and the values seen,
  and classifies clients (publisher, subscriber, query client, other
  async); `select` writes the chosen shapes to queries.jsonl.
  `tests/unit/test_workload.py`, checked to fail when the identifier rule
  is removed.
- Clients (clients skill): what each role becomes, Python code for each;
  `kdbmig/subscribe.py` replaces a tickerplant subscriber with polling over
  QWP that reads back a lookback window and hands each row over once. A
  plain `ts > last` poll was checked to lose a late row; the subscriber
  delivers new, same-timestamp and late rows once each
  (`tests/clients/test_subscribe.py`). Query binds on a SYMBOL column
  checked.
- `export_schema.py` writes `SHOW CREATE DATABASE INCLUDE ALL` to
  schema.sql with the server build; on QuestDB Enterprise the dump has
  users, groups, service accounts and grants and no credentials. The
  capture suite ends with it.

## 2026-12-03: Enterprise permissions; remote journal; q text fixes

- Minimal QuestDB Enterprise grants per step, measured with one service
  account per step holding only them (README, "QuestDB Enterprise
  permissions"): `HTTP` always; load `CREATE TABLE` (owners insert, drop
  and wait on their tables; `read_parquet()` needs no permission);
  validation `SELECT`; replay `CREATE TABLE`, `CREATE MATERIALIZED VIEW`
  and `SELECT` on the copied history tables.
- Remote journal: `kdbmig run assess` on the test host over SSH; the
  script's record arrived in the local journal with its run id, none was
  left on the host, and the output stayed clean.
- `parse_meta` returns an empty type for a blank `t` (meta could not type
  the column, q/ref/meta), so assess infers it from the data instead of
  treating a space as a type.
- Bytes in q text are two hex digits (`"X"$"42"` is `0x42`, q/ref/tok): the
  q CSV parser reads them so, and capture writes references the same way.
- `kdbmig_capture.q` takes a partitioned table's meta from the first
  partition with rows, since meta reads only the first item of each column
  and the latest partition may be empty.

## 2026-12-03: capture tested end to end; HDB layouts

- `tests/capture/fake_kdb.py`: a stand-in kdb+ serving a small HDB over IPC
  and answering exactly the q `capture.py` sends, each as KX's
  documentation defines it (anything else is a kdb+ error). The HDB: a
  date-partitioned table with `p#sym` and nearly every q type, nulls
  included, whose latest partition is empty; a splayed table keyed on a q
  time of day; an in-memory table with strings, an empty nested item and
  old dates; a function calling a namespaced one. `tests/capture/run.sh`
  runs capture (discover, attach, reference, export at 15 pages a
  partition), then assess, stage, load, verify_load and the harness on
  capture's own output: CAPTURE OK, 5/5.
- The IPC encoder now covers every type the decoder reads; every
  documented serialization example re-encodes to its published bytes, and
  every javakdb fixture to javakdb's uncompressed bytes.
- Fixes: export files are `part-000000.parquet` and assess sorts numbers in
  file names numerically (a partition with more than 10 pages loaded
  `part-10` before `part-2`, breaking row order); an empty nested item may
  be the empty general list `()`; export reads `meta` for column types and
  gives empty files the schema of the table's files with rows, since
  `meta` reads only the first item of each column (q/ref/meta) of the
  latest partition (q/ref/dotq `.Q.bv`), so an empty latest partition
  leaves list columns untyped; assess's order check reads q `time` columns.
- Segmented HDBs, several sym files and month or int partitions follow the
  documentation (queries over segments are transparent; enumerations are
  converted to values over IPC) but are untested: listed in the README.
- Synthetic 9/9, schema2 11/11 plus SKIP and all unit tests rerun.

## 2026-12-03: migration journal

- `journal.jsonl` in the migration directory records everything a
  migration does; `kdbmig journal render` writes `MIGRATION_LOG.md`, per
  table, query, function, dashboard and view, with a latest-status table.
  Each record: time, step, action, actor (script, agent or user), subject,
  input, output, note (anything beyond a direct translation), status,
  evidence, run id and a fingerprint of the plugin's scripts.
- Scripts record their own actions: capture (tables, functions, references,
  exports, attached function source), assess (each table's plan, with
  overrides.json named as user decisions), stage, load (the DDL run and the
  row count), verify_load, the harness (per query: the q, the whole
  translation file with the translator's notes, the status and first
  difference, so fix rounds show as history), replay (live tables and
  materialized views), convert_dashboard (gaps) and fill_translations.
- They print records as marked lines; `kdbmig run` strips them from the
  output and appends them to the local journal, also for remote runners,
  and records each run's start and end. `kdbmig journal add` records the
  agent's and the user's decisions. The translator's `--` notes and a
  port's docstring are its record of why.
- Synthetic 9/9 and schema2 11/11 plus SKIP rerun with the journal on,
  against a local QuestDB 10.2.0; `tests/unit/test_journal.py` covers
  collection, decisions and rendering. The remote path (records through
  SSH) was checked afterwards (see above).

## 2026-12-03: TLS to kdb+

- `capture --kdb tcps://host:port` for kdb+ started with `-E 1` or `-E 2`
  (code.kx.com/q/kb/ssl, /q/basics/cmdline). Settings as a q client reads
  them: `SSL_VERIFY_SERVER` YES (chain, the default), HOSTIP (chain and
  host name or IP), NO; `SSL_CA_CERT_FILE`/`PATH`, else the system CAs; a
  client certificate for `SSL_VERIFY_CLIENT=YES` servers; `KX_` names
  first. The client certificate is read only as `KX_SSL_CERT_FILE`, since
  OpenSSL and Python read a plain `SSL_CERT_FILE` as a CA bundle.
- Addresses: `host:port`, `tcp://`, `tcps://` and q's own `:host:port`
  forms; credentials in an address are refused. The kdb+ login now times
  out after 30 seconds with a hint (a plain client against a TLS-only
  server otherwise waits for the whole query timeout).
- `kdbmig` now forwards `KDB_USER` and `KDB_PASSWORD` to a remote runner
  (they were not forwarded before, so a remote capture logged in without
  them), and the kdb+ TLS settings; `kdbmig info` lists them.
- `tests/unit/test_qipc_tls.py`: 13 cases against a local TLS server that
  speaks the kdb+ handshake, with certificates made as on KX's TLS page;
  not tested against kdb+ itself.

## 2026-12-03: IPC decompression checked against javakdb

- kdb+ compresses only messages to non-local clients, so the decompressor
  had been checked against the algorithm only. `tests/unit/compressed.json`
  now holds eleven messages serialized by javakdb (Apache 2.0, commit
  2efe567, `c.serialize(2, x, zip)`), generated by
  `tests/unit/javakdb_fixtures/GenCompressed.java`: long, byte, symbol,
  char and float vectors, runs longer than 255 bytes, a table, a general
  list, a dictionary, and one incompressible message javakdb sends plain.
- `tests/unit/test_qipc_compressed.py`: all ten compressed messages
  decompress to the exact bytes javakdb writes without compression, and all
  eleven decode to the generated values, also when a local socket replays
  them as responses to `qipc.Connection` in odd-sized pieces.
- Negative checks: with a deliberately wrong hash-table rule in
  `_uncompress` (hashing up to the write position after a back-reference),
  7 of the 10 compressed messages come out wrong; a single
  flipped byte in any message gives wrong bytes or a refused
  back-reference.

## 2026-12-02 (end of day): capture from kdb+ without writing q; README for people

- New first step, `/kdb-to-questdb:capture`, with four paths the user
  chooses from: A over IPC (everything from a running kdb+), B IPC plus an
  on-host export for large HDBs, C on-host only (no network path), D the
  customer's own Parquet export.
- `capture.py`: `discover` (tables[], meta, .Q.pf/.Q.pv/.Q.cn partitions
  and counts, every q function's source from `\f` and `value`, skipping the
  single-letter namespaces KX reserves), `attach` (adds to each query the
  source of the functions it calls, transitively), `reference` (runs each
  query, saves q text CSV), `export` (pages each partition with `i within`,
  as the .Q.ind docs advise, into Parquet in the layout assess reads).
- `kdbmig/qipc.py`: a kdb+ IPC client written from code.kx.com (handshake
  and capability byte, message header, serialization of atoms, vectors,
  lists, dictionaries, tables, keyed tables, lambdas; nulls from the C API
  page; errors as type -128). Decompression follows the algorithm KX's IPC
  page points to (javakdb, Apache 2.0, credited in NOTICE).
  `tests/unit/test_qipc.py` decodes and encodes every byte example on the
  serialization page.
- `q/kdbmig_capture.q`: the same on the kdb+ host in one command, or loaded
  into a gateway (`.kdbmig.run`). Only reads; writes meta, functions,
  inventory, export (q CSV at `\P 0`; nested columns as text; enumerations
  resolved with `value`) and references. Every construct cited to
  code.kx.com in its header.
- stage: q CSV list columns (numeric lists as space-separated text, symbol
  lists in q form) and empty tables (an empty Parquet file with the right
  types instead of an error).
- README restructured for a first reader: what it does, quick start (what
  you need, install, connect, start), the migration step by step with what
  you decide and what proves each step, then results and reference
  material. Plugin README and the migrate, assess and validate skills point
  to capture instead of q snippets to run by hand.
- Schema 2 11/11 plus SKIP and synthetic 9/9 rerun after the stage change.

## 2026-12-02 (late night): Python ports for q that SQL cannot express

- A translation can now be `translations/<id>.py`: `run(db, params)` reads
  over QWP and returns q's result; a write-back port also sets `RESULT_SQL`.
  The harness runs a port with the same comparison; it runs a write-back
  port twice, then reads `RESULT_SQL`, so a port that duplicates rows on a
  rerun fails (`kdbmig/port.py`). `qpy.py` lets the translator try a port
  (`--allow-write` required for write-back). `queries.jsonl` lines carry the
  q source of the functions a query calls in `functions`.
- The q-translator agent, the translate and validate skills and the
  kdb-to-questdb skill ("Python ports": scan, over, `update ... by`, null
  comparisons, stable sorts, `lj` with duplicate keys) describe it, each q
  rule cited to code.kx.com.
- `tests/schema2` gained `.risk.breaches` (running notional per user,
  reset when a fill would exceed the account limit: a scan with a branch)
  and `.risk.eod` (the same per trade date, appended to `riskEod`).
  References follow q's documented rules: any value exceeds a null, so the
  user without an account (null limit) resets on every fill; `0w` never
  resets; a binary scan starts from `f[x; first y]`.
- A translator agent given only queries.jsonl, assessment.md and the
  plugin's instructions ported both blind; both pass. Schema2 is 11/11 plus
  the correct SKIP; synthetic 9/9; replays identical.
- Negative checks: the same port treating a null limit as "no limit" fails
  (acc-005 breaches 0 against q's 1152); the write-back port without DEDUP
  fails because every row is doubled after the second run.
- `lj` with duplicate keys: q's reference calls duplicate-key operations
  undefined (q/basics/dictsandtables); KX's query-scaling whitepaper shows
  the join using the first value. The skill now cites both and says to flag
  duplicates to the user.

## 2026-12-02 (late): dashboards mapping for the notebook dashboards PR

- questdb/ui #635 (draft, "feat: notebook dashboards") adds to
  `apply_notebook_state`: `chart_config.visual` (16 components),
  `custom_option_json` (ECharts options, no JavaScript), new presets
  (heatmap, band, rangeBar, boxplot, events), `formats`, `interactions`
  (click and brush set variables), `grid_mode`, `chart_sync`; plus
  `get_cell` render reports and cell images. Read from the PR's
  `shared-definitions.json` at `dc223d4`, diffed against `main`.
- `MAPPING.md` has a "Pending" section mapping KX widgets to it: Heatmap,
  Gauge, Bullet, Sankey, Sunburst, Graph, GeoMap points, Trade (order book),
  grid formats and selections, ChartGL bounds, heatmap layers, horizontal
  bars, bubbles and annotations; Radar, TreeView, Contour and ChartVega
  through custom charts. Still gaps: Chart3D, CompareChart, write-back,
  buttons and navigation, notifications, popups, themes, push streaming.
  `convert_dashboard.py` is unchanged until the PR merges.

## 2026-12-02 (night): infinity blind spot closed; TLS and tokens

- REST's JSON and `/exp` CSV print an infinite double as null or an empty
  cell, so the harness could not tell a q `0w` from a null and accepted
  `0w` against an empty cell (a translation that wrongly returned null
  passed too). The harness, `verify_load` and replay's check now read
  QuestDB over QWP (`kdbmig/qwp.py`), which returns the doubles themselves,
  and write the result in `/exp`'s CSV layout with `Infinity`/`-Infinity`.
  `compare.py` no longer equates infinity with null. Probed first: QWP
  returns stored infinity as `inf` (the earlier "None" was a SQL literal,
  `cast('Infinity' as double)`, which QuestDB evaluates to null).
- Checked: schema2 `fills_per_account_lj` (q `0w` in `accounts.limit`)
  passes with QuestDB returning Infinity, and the same query with that one
  cell nulled now FAILs on it (the old harness passed both). Schema2 9/9 +
  SKIP, synthetic 9/9, both `verify_load` OK and replays identical.
- Connections: `--host` (and kdbmig.json `host`) takes `host:port` or a QWP
  connect string; `kdbmig/qdb.py` derives REST from it (https for wss,
  `tls_roots` as CA file, `tls_verify=unsafe_off`) and adds credentials from
  `QDB_TOKEN` or `QDB_USERNAME`/`QDB_PASSWORD` (Bearer or Basic). `kdbmig`
  forwards those variables to a remote runner on stdin, masks secrets in
  `kdbmig info`, and creates the remote directory on first sync (it failed
  before). Tested against open source behind a TLS proxy on the test host:
  self-signed with `unsafe_off`, private CA with `tls_roots`, and a clean
  refusal without either, for REST and QWP; the token reached both as a
  Bearer header. Rust TLS (QWP) rejects a self-signed certificate used as
  its own CA (`CaUsedAsEndEntity`): `tls_roots` needs a real CA.
- `qsql.py` (the translator's check) also reads over QWP now, streaming
  batches and formatting only the rows it prints, so the translator sees
  `Infinity` where q has `0w`. Column types print as SQL names
  (`TIMESTAMP_NS`, `DOUBLE[]`); EXPLAIN, empty results and errors checked.

## 2026-12-02 (evening): q semantics checked against KX's documentation

Every q claim in the skill and the fixtures was checked against
code.kx.com (q reference pages for each function, qSQL, joins, datatypes,
attributes, .Q, file text). Corrections:

- `sum` over a real returns a real (domain and range table,
  code.kx.com/q/ref/sum), accumulated in single precision. The skill's rule
  `sum(x::double)` was wrong; the native QuestDB FLOAT sum is the faithful
  translation. TAQ query 62, the "one real error" of the blind run, was
  right before it was "fixed": `translations/v1.psv` is now identical to
  `v0-blind.psv`. DuckDB's double sum for 62 is a 17th reference departure;
  a double reference cannot reproduce single-precision accumulation, so 62
  is compared at float32 tolerance (`float_rel` 1e-4, new per-query harness
  option). Same correction in the dashboard translations and views.
- `mavg`: the page's prose says nulls are replaced by zero, but its own
  example (`5 mavg 0N 2 0N 5 7 0N`) only fits skipping them, which is what
  QuestDB's window avg does: plain `avg(x)` stays, without
  `coalesce(x, 0)`. `msum` counts nulls as zero, `mmin`
  treats a null as the minimum (q/ref/msum, /mmin): rules added, and the
  QuestDB forms were checked on rows with nulls. `mmax` gives `-0W` for a
  window of leading nulls (q/ref/max).
- `count distinct` counts a null as a value; QuestDB's `count_distinct`
  ignores nulls (checked): rule added.
- `lj` with duplicate keys in the right table: see the later entry (q calls
  it undefined; KX's query-scaling whitepaper shows the first value used).
  `wj1` on an empty window applies the aggregate to an empty list (`max`
  gives `-0W`, `sum` 0, `count` 0); QuestDB's WINDOW JOIN gives NULL for
  `max` and 0 for `count` (checked).
- Not supported by the docs, so removed: `.Q.dpft` sorting (the docs only
  say it saves the partition with the field second).
- Fixtures: no q keywords as names (`group`, `value`, `fills` are q
  keywords: renamed to `offset`, `sample`, `executions`); booleans in q CSV
  as `1`/`0` (as KX's NYSETAQBenchmarks states for kdb+-loadable CSV), and
  assess reads a 0/1-only CSV column as boolean; the order book's `meta`
  attribute is `g#` (`p#` asserts adjacent equal values, which the book's
  receive order does not have).
- Harness accepts ISO months (`2026-07`); the reference-capture q snippet
  sets `\P 0` (`\P`, default 7 digits, applies to text output,
  code.kx.com/q/basics/syscmds).
- Confirmed as written: `%` returns float, `avg` ignores nulls, `wavg`
  weights on the left, dev/var population and sdev/svar sample, `med`
  averages the middle two, `deltas` first item, `differ` first `1b`,
  `ema` starts at the first value, `fills` forward, `xbar` rounds down,
  `distinct` first-occurrence order, `within` inclusive, keyed `select by`
  sorted by key, `select by` without aggregates gives the last row,
  duplicate names get 1, 2 suffixes, `select[n]`/`[-n]`, where clauses
  left to right, `aj` takes the last matching row and gives nulls without
  one, `wj` includes the prevailing quote and `wj1` does not, `fby`, `bin`
  (-1 below the first), stable `xasc`/`xdesc`, `ungroup`.

## 2026-12-02 (later): second schema, licence, README

- `tests/schema2`: an export built to differ from TAQ and from the first
  fixture (month-partitioned order book with arrays, unsorted; raw q epochs;
  unique ids; symbol lists; q CSV with commas, quotes, newline, Unicode, 0w,
  null dates, keyword names; dateless durations; empty table). Assess,
  load, verify, replay all pass; fresh blind translator 9/9 plus the
  correct SKIP of a q function call.
- Defects it exposed, all fixed: staged file paths collided when two
  partitions had files with the same name (row count gate caught it);
  `(days + 10957) * 86400000` INT overflow in the raw q date conversion;
  q datetime rounding mismatch in the verifier; unique ids planned as
  SYMBOL in small tables; symbol lists had no rule; QuestDB CSV export
  escapes newlines in values.
- QuestDB inconsistency on infinite doubles: stored, compared and
  aggregated as infinity (count counts it), but `x IS NULL` is true in
  WHERE and projections while `CASE WHEN x IS NULL` says not null, and
  JSON/CSV print it empty. Documented in the skill; assess flags 0w columns.
- Replay sorts each table stably by designated timestamp before merging
  (exports need not be time-sorted).
- Apache 2.0 LICENSE and NOTICE (KX repositories credited; neither ships a
  NOTICE). README rewritten to be self-contained.

## 2026-12-02: plugin, generic scripts for any schema

- The work is now a Claude Code plugin (`plugin/`, marketplace entry in
  `.claude-plugin/`; `claude plugin validate` passes): skills migrate,
  assess, load, translate, validate, replay, dashboards, the
  kdb-to-questdb knowledge skill, the `q-translator` agent (blind to
  reference outputs), and `bin/kdbmig` to run scripts locally or over SSH.
- Scripts no longer assume TAQ. `assess.py` plans any export (Parquet or q
  CSV, HDB date partitions, optional `meta` output in console or CSV form)
  into `manifest.json` + `assessment.md`; `stage.py`, `load.py`,
  `verify_load.py`, `harness.py`, `replay.py` all read the manifest.
- QuestDB 10.2 `read_parquet` probed type by type. Found and handled: null
  bool/int8/int16 read as false/0; fixed binary(16) unsupported;
  `list<int64>` reads wrong values; an empty list reads as `[null]`;
  time/duration read as raw units. Also `INT * INT` overflows in SQL (a q
  time in ms times 1e6): first load of the synthetic `cutoff` column was
  wrong with correct row counts.
- `verify_load.py` checks every column against the export after the same
  conversions: exact integer and temporal checksums (sum of x / P and
  x % P), float sums, null counts, distinct symbols, string lengths, array
  lengths and elements. A deliberate +1 on one long and +1h on one
  timestamp were caught; the first version (min/max/float sums) missed them.
- Synthetic non-TAQ fixture (`tests/synthetic/`): every q type, keyword
  column names (order, group, value), nulls, guid, unsigned byte, raw q
  months, q time/minute/second, int and float lists, a sym-sorted HDB over
  three dates, a reference table, a q CSV export without meta. 9 q queries
  with references computed in Python to q semantics (not real kdb+ output).
  Blind q-translator: 9/9 PASS (first run 8 PASS + 1 ORDER, which was a
  fixture bug: syms not sorted as `.Q.dpft` writes them). `run.sh` passes
  end to end including replay.
- TAQ through the generic pipeline: same row counts, VERIFY OK, harness
  84/84 (v1) and 21/21 (held-out), replay 09:30-10:00 1,220,923 ticks in
  7.4 s, identical to history, views populated. The old TAQ-only
  `load_questdb.py`, `tick_replay.py`, `harness.py`, `run-harness.sh` are
  removed; `examples/taq/` holds the TAQ runners.
- assess found the KX TAQ Parquet is sym-sorted while the benchmark's q
  tables are time-sorted: an export's order is not always the kdb+ table
  order. The assess skill now asks the user to confirm it.
- Not bundled: the QuestDB MCP (a plugin copy would be a second server next
  to the user's own).

Open decision for the user: package the work as a Claude Code plugin
(skill + workflow commands + bundled scripts + restricted translator agent
+ QuestDB MCP), generalising the TAQ-specific parts (hard-coded column
lists in the loader and replay, benchmark parameters in the harness) to
read schemas from kdb `meta` output. Benchmark corrections and the held-out
set would stay as the plugin's test suite.

Live console check (2026-12-01): both converted notebooks render (charts,
axes, highlight rules, `false` refresh values accepted). Table panes of
100px showed headers only; converter now uses 170px minimum.

## 2026-12-01

### Final scores, held-out set, index experiment, replay, dashboards
- Corrected reference final (17 correction rules on 16 queries; the last
  one adds ORDER BY minute to DuckDB pivots 24-27, which q sorts by key).
- Blind v0: 83/84 against it (only 62 fails). v1 (62 fixed): 84/84.
- Held-out set (`heldout/`, 21 new q queries covering deltas, ema, mmax,
  wj with prevailing quote, select[n]/[-n], lj, like, count distinct,
  duplicate output names, fby before another constraint): 21/21 translated
  with the skill and 21/21 without. The skill did not change accuracy for a
  strong model that self-checks; skill gaps the agent reported were added
  (wj, ema, lj, select[n], naming) and the misleading `deltas` row fixed.
- Index experiment (`scripts/index-experiment.sh`,
  `results/index-experiment-table.md`): 84/84 identical with posting index,
  `no_index` hint and covering index. Index faster on selective single-symbol
  queries; `no_index` 1.5-4x faster on aggregations over 50/1000-symbol
  lists; covering gained little and slowed 18, 19, 82. Single runs on a
  small cached dataset: indicative only.
- Tick replay (`scripts/tick_replay.py`): 09:30-10:00, 1,220,923 ticks at
  about 51,500 ticks/s from one Python QWP sender; rt_trade and rt_quote
  identical to history row by row in order; views rt_bars_1m (1238 bars)
  and rt_last_quote (88 rows = 88 quoted symbols).
- Dashboards: `dashboards/fill_translations.py` fills translated SQL into
  the converted notebooks and runs each with the notebook variables; 10 of
  11 cell queries translated and running (the 11th is a server-side q
  analytic whose body is not in the dashboard).
- Harness result files for every run are in `results/`.

### Blind baseline scored; DuckDB reference corrected to q semantics
- Blind baseline (`translations/v0-blind.psv`, written by an agent that
  could not see KX's DuckDB/SQL translations or reference outputs) against
  KX's DuckDB outputs: 67 PASS, 3 ORDER, 14 FAIL out of 84.
- Investigation: 16 of the 17 non-passes are cases where KX's DuckDB
  translation departs from the q query, not translation errors:
  - Pivots 24-29: q `.pvt.pivot` names columns by the bare value
    (`src/pivot.q` getColNameFn); DuckDB `AS avgLiqWMid` gives `B_avgLiqWMid`.
  - 20-23, 49, 50: when bsize+asize=0 the weighted mid is 0/0. q gives null
    and avg skips it; DuckDB gives NaN and AVG propagates it.
  - 18, 19: DuckDB query has no ORDER BY; its output breaks the `time,idx`
    order querymeta declares (checked with `scripts/check_sorted.py`).
  - 54: DuckDB windows order by `time` only; two ZETA trades share
    08:02:14.241827729 and DuckDB reversed them (source PSV has seq 29980
    then 29981, as QuestDB returns).
  - 61: DuckDB sorts `seqDecr` by value; q lists them in table order
    (8831750 at 14:23 before 8764810 at 14:30).
  - KX's compareOutput.q would not flag the NaN cases: a q null is less
    than anything, so `threshold > abs a-b` passes.
- `scripts/duckdb_qsemantics.py` applies these corrections (each must apply
  or it fails) and `scripts/phase0-qsem.sh` reruns the 16 queries with the
  same solution settings into `output/DuckDB_qsem` (other 68 outputs are the
  originals). The harness now defaults to this reference (`REF=`).
- One real translation error: 62 `sum size` over FLOAT. QuestDB GROUP BY
  `sum(FLOAT)` accumulates in float32 (11513951) while the reference
  accumulates in double (11514069.77). Fixed in `translations/v1.psv` with
  `sum(size::double)`. Whether kdb's `sum` of reals matches the double result
  needs a real kdb run to confirm (KX claims engine equivalence).
- Row order behaviour confirmed on real data: QuestDB keeps arrival order
  for timestamp ties in plain selects, stable ORDER BY, ASOF JOIN picks the
  last of tied right rows like `aj`.

### Dashboard converter groundwork (Phase 3)
- `dashboards/MAPPING.md`: every KX component, ChartGL layer, Datagrid
  feature, ViewState and data source type mapped to notebook cells, charts,
  variables and refresh, each with fidelity and a cited KX source file.
- `dashboards/convert.py` (stdlib, deterministic): KX dashboard JSON to one
  `apply_notebook_state` payload per screen, a console import file, and a
  report. q queries are not translated: each becomes a `TODO(translate)`
  placeholder with the original q, so the kdb skill and harness handle them.
  `--check` validates against the tool schema and the example notebooks.
- Fixture `dashboards/fixtures/taq_market_monitor.kx.json` (written from the
  schema, two screens, gaps on purpose) converts and passes `--check`; also
  tried on three dashboards produced by KX's own `generate.js`.
- Gaps: heatmap, gauge, radar, sankey, sunburst, 3D, maps, graph fall back
  to tables; write-back, actions, notifications, popups are reported only;
  streaming becomes 1s polling.
- Unverified until tried in a live console: `false` refresh values in the
  export, grid `h` unit, highlight rules in the export, import id clashes.

### Skill and harness extras
- `skills/kdb-to-questdb/SKILL.md` started: type mapping (checked against the
  QuestDB data types page: BYTE/SHORT/BOOLEAN not nullable, BYTE signed),
  schema and load rules, row order, attributes to posting index, architecture
  mapping. Query mapping section waits for harness evidence.
- Harness `--hint no_index|no_covering` (`HINT=` in run-harness.sh) injects
  an optimizer hint into every SELECT; smoke 1-4 pass with `no_index` too.

### Validation harness (Phase 2 groundwork)
- `scripts/harness.py`: runs each QuestDB translation through `/exp` and
  compares with the reference CSV following KX's `compareOutput.q` rules
  (row count, column names as a set, cells in row order, floats within 5e-5,
  plus a 1e-6 relative tolerance). Normalises engine representation: q
  timespans, times and ISO timestamps all become ns since midnight;
  booleans; nulls/NaN; surrounding whitespace.
- Queries with an empty `sortby` in `querymeta.psv` (20, 21, 34-36, 76, 77)
  have no defined order and are compared as multisets.
- An ordered mismatch is re-checked ignoring order and reported as `ORDER`
  when only the order differs (files up to 200 MB).
- `scripts/run-harness.sh NAME [IDX]` runs it on the playground and writes
  `/data/harness/NAME/{results.jsonl,summary.json,harness.done}`.
- Smoke translations 1-4 (`translations/smoke.psv`) all PASS in row order,
  including 759,435 trades: QuestDB's timestamp order with arrival-order ties
  reproduces kdb's `time`-sorted table exactly when loaded in file order.
- Negative test (`translations/negative.psv`) is caught: reordered rows ->
  ORDER, price off by 0.1% -> FAIL with row and column, missing column ->
  FAIL.

### QuestDB load
- `scripts/load_questdb.py`: server-side `INSERT ... SELECT FROM
  read_parquet()` in file order. `trade` 759,435 rows and `quote` 9,168,839
  rows match Parquet; 13 s total. `time` = date + timespan as TIMESTAMP_NS
  (designated, New York wall clock as in kdb); other timespans also
  TIMESTAMP_NS; char/string columns SYMBOL; posting index on `sym`.
- `master` (87) and `exnames` (19) as plain tables; `timeBuckets` (7) as a
  table with designated `bound`, so q `bin` can become an ASOF JOIN.
- Parameter symbols: freqInstr ZSL and infreqInstr ZJK exist. The list
  parameters contain deliberate non-existent lowercase symbols and the
  1000-list repeats 101 distinct values.

### Phase 0 reference results
- NYSE TAQ `tiny` (Z symbols), 2026-07-01: PSV 861 MB, Parquet 520 MB.
- DuckDB reference outputs for 84/84 queries in
  `/data/taq/tiny/reference/20260701/output/DuckDB_Index_` (1.6 GB).
- Queries 24-29 (PIVOT) failed in KX's runner: DuckDB rejects bound
  parameters in dynamic PIVOT. Fixed by `scripts/duckdb_inline_params.py` +
  `scripts/phase0-pivots.sh` (parameters inlined, same solution settings).
- Long jobs now signal completion with marker files watched by
  `scripts/waitfor.sh` (two missed completions earlier today).
