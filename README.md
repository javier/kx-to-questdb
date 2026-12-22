# kx-to-questdb

[![tests](https://github.com/javier/kx-to-questdb/actions/workflows/tests.yml/badge.svg)](https://github.com/javier/kx-to-questdb/actions/workflows/tests.yml)

Move a KX stack to QuestDB: kdb+ databases and the q that runs on them, the
tickerplant feeding them, their access control, and the KX Dashboards built
on top. An agent does the judgement work and scripts do everything that
touches data. This is a Claude Code plugin.
Point it at your kdb+ and a QuestDB instance, and it will:

1. collect your tables, their schemas, your q functions and the results of
   the queries you run today, straight from kdb+;
2. plan the QuestDB schema with you, load every table and prove each column
   arrived intact;
3. translate your q queries to QuestDB SQL (or to Python where SQL cannot
   express the q), without looking at the expected answers;
4. run every translation against QuestDB and compare it, row by row, with
   what kdb+ returned, fixing what differs;
5. replace the tickerplant path with QuestDB ingestion and prove the live
   tables match history;
6. convert KX Dashboards to QuestDB Web Console notebooks;
7. list the applications that talk to kdb+ (optionally by logging a
   replica's traffic for a day, which also finds the q in use) and draft
   what each becomes: feed handlers, subscribers, query clients;
8. on QuestDB Enterprise, map kdb+ access control (its user file, the
   checks in its message handlers, entitlement tables that filter rows) to
   users, groups, grants and row-level security, and verify it as each
   user;
9. write the final QuestDB schema as replayable SQL, with a log of how
   every object got there.

**The rule throughout: the model never moves or checks data.** The agent
decides and writes code; deterministic scripts load, convert and compare.
Every "migrated" or "equivalent" in a report is a script's output, not the
model's opinion.

**Status: proof of concept.** The migration path (assess, load, verify,
translate, validate, replay, dashboards) has been run end to end on QuestDB
against three different schemas (see [Results](#results)). Capture (over
IPC and with the on-host script), the workload listener, the tickerplant
bridge and the shadow comparison are tested against real q processes run
on [PeachQ](https://github.com/peachq-org/peachq), an independent MIT
implementation of q, as well as against stand-ins written from KX's
documentation; the permissions mapping on QuestDB Enterprise. The unit
tests and the end to end suites run on every push
([Tests](#tests-and-how-to-reproduce-them)). No result, reference or test
in this repository was produced with a KX binary (kdb+, KDB-X or PyKX),
and none needs one: translation references come from DuckDB queries
corrected to q semantics or from Python; the PeachQ suite checks the
plugin's protocol work, not translation semantics. Before relying on a
translation, validate it against output captured from your own kdb+ (the
plugin's capture step does that; see [Limits](#limits-and-open-items)).

---

## Contents

1. [Quick start](#quick-start), with [what the agent will ask you](#what-the-agent-will-ask-you) and how to [try it without kdb+](#try-it-without-kdb)
2. [A migration, step by step](#a-migration-step-by-step)
3. [Results](#results)
4. [How it works](#how-it-works)
5. [Files and formats](#files-and-formats)
6. [How validation works](#how-validation-works)
7. [What we found](#what-we-found)
8. [Tests and how to reproduce them](#tests-and-how-to-reproduce-them)
9. [Repository layout](#repository-layout)
10. [Limits and open items](#limits-and-open-items)
11. [Licensing and credits](#licensing-and-credits)

---

## Quick start

### What you need

- **Claude Code**, where you run the migration.
- **A QuestDB instance**, version 10.2 or newer, reachable on port 9000 (Web
  Console, REST and QWP all use it), with `cairo.sql.copy.root` set to a
  directory the export can be written into. With Docker, for example:
  `-v /data/import:/import -e QDB_CAIRO_SQL_COPY_ROOT=/import`.
- **Access to your kdb+**, one of:
  - a kdb+ process the plugin's machine can connect to (host, port, and a
    user if it requires one): the plugin then collects everything itself;
  - or someone who can run one command on the kdb+ host: the plugin writes
    the script and tells you the exact command.
- **[uv](https://docs.astral.sh/uv/)** where the scripts run (your machine,
  or a host near the data reached over SSH). Each script declares Python
  3.12+ and the exact versions of its dependencies (the ones the tests pass
  with: questdb 6.1.0, pyarrow 26.0.1, numpy 2.5.5, pandas 3.1.1); uv
  installs them, and a matching Python if the machine has none. To move to
  newer versions, change the pins in the script headers and run the tests.
- Recommended: the `questdb` skill and the QuestDB MCP server (the latter
  only to apply converted dashboards to a live console; set it up as in
  [Dashboards](#dashboards-point-the-questdb-mcp-at-this-questdb)).

### Install

```
/plugin marketplace add javier/kx-to-questdb
/plugin install kdb-to-questdb@kx-to-questdb
```

### Connect

Create a migration directory and, in it, `kdbmig.json` saying where QuestDB
is:

```json
{"host": "localhost:9000"}
```

If the data and QuestDB are on another machine, add how to reach it (the
plugin copies its scripts there and runs them over SSH):

```json
{"host": "localhost:9000",
 "remote": {"ssh": ["ssh", "-i", "~/.ssh/key.pem", "ubuntu@10.0.0.5"], "dir": "/data/work/kdbmig"}}
```

Credentials never go in this file; set them in your shell:

- kdb+: `KDB_USER` and `KDB_PASSWORD` whenever a kdb+ process asks for a
  login (`-u` or `-U`), on any edition.
- QuestDB: nothing for open source with default settings. QuestDB
  Enterprise takes `QDB_TOKEN`, or `QDB_USERNAME` and `QDB_PASSWORD`; for
  TLS and tokens see [Connecting to QuestDB](#connecting-to-questdb).

### Dashboards: point the QuestDB MCP at this QuestDB

Only if you have KX Dashboards to migrate. The QuestDB MCP server applies
the converted notebooks to a Web Console you pair it with, and it pairs
with the console in its own setting `CONSOLE_ORIGIN`, not with
`kdbmig.json`'s host. Check it from the migration directory:

```
claude mcp get questdb
```

If it is missing, or its `CONSOLE_ORIGIN` is not your migration's QuestDB,
add a server for this directory only (`--scope local`: it takes precedence
over a server of the same name in your user settings, so your other
projects keep theirs). Run it in the migration directory, before starting
Claude Code, or after `/exit` and then `claude --continue`:

```
claude mcp add --scope local questdb -e CONSOLE_ORIGIN=http://localhost:9000 -- npx -y @questdb/mcp-server-questdb@0.5.0
```

Use your QuestDB's address and the same command your existing server
runs, if you have one (`claude mcp get questdb` shows it). Then open the
console in your browser; the agent gives you the pairing link when it gets
to dashboards. Without the MCP, the agent writes an export file you import
from the console's tab menu instead.

### Start

In Claude Code, from the migration directory:

```
/kdb-to-questdb:migrate
```

The agent takes it from there, one step at a time, and stops for your
decisions. You can stop at any point and resume later: everything lives in
files in the migration directory, and `STATUS.md` says where things stand.

Everything the migration does is recorded in `journal.jsonl`, and
`MIGRATION_LOG.md` (`kdbmig journal render`) is the readable version: for
every table, query, q function and dashboard, what went in (the q, the
meta), what came out (the DDL, the SQL with the translator's notes, the
Python port), who decided (a script, the agent, or you), why, and the
result of every check, in order. Anything that is more than a direct
translation (an `ORDER BY` added for q's table order, a port, a skip, a
type or partitioning choice) carries a note. Scripts record their own
actions, also when they run on a remote host; the agent records its
decisions and yours with `kdbmig journal add`.

### Try it without kdb+

No kdb+ at hand? The repository has a small estate that runs on
[PeachQ](https://github.com/peachq-org/peachq), an independent MIT
implementation of q: an HDB with logins, an access handler and q functions,
and a tickerplant that publishes all the time. It is the estate the test
suite uses, so every step of a migration works on it.

1. Download PeachQ's `q` for your platform from its
   [latest release](https://github.com/peachq-org/peachq/releases/latest)
   and unpack it (on macOS: `xattr -dr com.apple.quarantine .` in its
   directory).
2. Clone this repository and start the estate (it stays running):
   ```
   bash tests/peachq/estate.sh start ~/kdbmig-demo /path/to/peachq/q
   ```
   HDB on `localhost:5012`, tickerplant on `localhost:5010`.
3. Start QuestDB with a copy root, for example
   `docker run -d --name kdbmig-demo -p 9000:9000 -e QDB_CAIRO_SQL_COPY_ROOT=/import -v ~/kdbmig-demo/import:/import questdb/questdb:10.2.0`.
4. In an empty migration directory, write `kdbmig.json` with
   `{"host": "localhost:9000"}`, then, before starting Claude Code:
   ```
   export KDB_USER=admin KDB_PASSWORD=test-only-admin
   export KDB_PASSWORD_ALICE=test-only-alice KDB_PASSWORD_BOB=test-only-bob
   ```
5. Run `/kdb-to-questdb:migrate`. Answers: capture from the HDB
   (`localhost:5012`); the copy root is `~/kdbmig-demo/import`; the
   tickerplant publishes `pq_trade` and `pq_quote` and keeps the day's
   rows, so it is also the RDB to catch up from; alice and bob are the
   entitled users. Nothing queries the estate on its own, so for the list
   of queries (C4) point the agent at `tests/peachq/queries.jsonl`. There
   are no client programs or dashboards to migrate.

Stop it with `bash tests/peachq/estate.sh stop ~/kdbmig-demo`. PeachQ is
not kdb+: use it to see how the plugin works, not to judge translations.

### What the agent will ask you

Have these answers at hand, or the names of the people who have them. The
agent works out what it can from kdb+ and QuestDB first (it connects,
reads `meta` and row counts) and asks only what it cannot know; where a
default is shown, it recommends that unless you say otherwise.
Each question starts with its ID and the wording below, so you
can find it here. The order is the agent's, not the table's, and
a question whose answer the agent can work out is not asked: the
first one you see may well be C4.

**Capture**

| ID | Question | What decides it | Default |
|---|---|---|---|
| C1 | Which kdb+ process to capture from? | The one holding the history and the q functions: the HDB, or a gateway that sees it. The tickerplant and RDB are asked for later, for the parallel run. | the HDB |
| C2 | (Only if a plain login fails) Is kdb+ on TLS, and with which CA? | What your q clients set (`KX_SSL_CA_CERT_FILE`, `SSL_VERIFY_SERVER`). | |
| C3 | (Only if not obvious) Pull the data over IPC, or export on the kdb+ host? | Rows, row width and the network: the agent shows its estimate. | IPC when kdb+ is close or the estimate is under 10 minutes |
| C4 | Where does the list of q queries come from? | If nobody has it: log a day of real traffic (next row). Otherwise your gateway code, dashboards, scripts. | log the traffic |
| C5 | Where may the listener log, and for how long? | A replica, a test gateway, the HDB or RDB clients query; never a primary tickerplant. One business day; scheduled weekly or month-end jobs separately. | an HDB or replica, one day |
| C6 | A query writes a table (an end of day job): run it on a copy of the HDB, use its past output, or translate only? | How fast a scratch q process can load the HDB, and whether the job's output for a past date exists. | its past output when there is one |
| C7 | Logins of a few entitled users? | Only if queries filter by user (`.z.u`): their own results, and the calls kdb+ refuses them, become the reference for their row filters. Passwords go in `KDB_PASSWORD_<USER>`: `/exit`, export them, `claude --continue`. | optional |
| C8 | (Only if no caller is found) Migrate functions nobody called while the listener ran? | The agent first checks dashboards, scheduled jobs and other functions for callers; one with a caller is migrated without asking. | yes, unless you know it is retired |

**Assess**

| ID | Question | What decides it | Default |
|---|---|---|---|
| A1 | Which tables does the tickerplant publish? | They are partitioned by day at most, so a day can be reloaded after an outage of the bridge. | |
| A2 | Which timestamp is each table keyed on? | Usually `date` plus the `time` column. Tables without one get `as_of`, their load time. | the script's pick |
| A3 | Do reference tables have a key (`sym`, `user`)? | With a key, reloading a snapshot replaces its rows. | |
| A4 | Partitioning | Rows per day (30 to 80M rows per partition is the sweet spot), and your retention by day. | DAY for live tables, else the rows rule |
| A5 | SYMBOL or VARCHAR for near-unique symbols (order ids)? | Distinct values compared with rows. | VARCHAR when nearly unique |
| A6 | Do your users rely on q's table order (sym, then time)? | Whether code reads rows in order without sorting. | yes: translations add `ORDER BY sym, time` |

**Translate and validate**

| ID | Question | What decides it | Default |
|---|---|---|---|
| T1 | Review each Python port, and the table each writing port creates | Ports are code that runs against your QuestDB. | |
| T2 | What remains after the fix rounds | The agent classifies each failure; some need knowledge of your environment. | |

**Replay and the parallel run**

| ID | Question | What decides it | Default |
|---|---|---|---|
| R1 | What do your RDB or CEP processes compute live (bars, last value per key)? | They become materialized views. | the shapes the logged queries ask for |
| R2 | Start the bridge, with which RDB to catch up from? | The tickerplant owner agrees to one more subscriber; the RDB fills the day so far. | yes, with the RDB |
| R3 | Which queries to compare live, how often? | Queries on today's data; a window ending a minute or two before now. | 5 minute windows, every 5 minutes |

**Clients, dashboards, permissions, finish**

| ID | Question | What decides it | Default |
|---|---|---|---|
| F1 | Language and owner of each client program | Its replacement is drafted in that language. | |
| F2 | Where does the tickerplant's data come from? | The feed handler becomes a QWP sender in that program. | |
| F3 | Approve the access mapping (Enterprise) | Which kdb+ rules map, which cannot (listed with what they leave open). An admin gets what the log shows they did. | |
| F4 | Drop the migration's scratch tables (`kdbmig_*`)? | Nothing of yours is named `kdbmig_`. | yes |
| F5 | (Only for dashboards, if the QuestDB MCP opens another console) Point the QuestDB MCP at this QuestDB? | Pairing uses the MCP server's `CONSOLE_ORIGIN`, not `kdbmig.json`. A `local`-scope server of the same name changes it for this folder only: `/exit`, `claude mcp add --scope local questdb -e CONSOLE_ORIGIN=http://<host> -- <command>`, `claude --continue`. | yes, local scope; or import the export file instead |
| F6 | (Only if a kdb+ user is named like QuestDB's built-in administrator, `admin` by default) What does that kdb+ user become? | The built-in administrator has full rights; the kdb+ user usually needs only what the log shows. | a new user, `kdb_admin`, with those grants |

---

## A migration, step by step

What each step does, what the agent asks you, and what proves it worked.
Each step is a skill (`/kdb-to-questdb:<step>`); the commands shown are what
the agent runs, and you can run them yourself with `kdbmig run`.

### Before you start: which q, which clients? (optional)

If nobody has the full list of q queries in use and the programs that
connect to kdb+, the discover step logs what a kdb+ process receives for a
day and summarises it. It changes that process's message handlers until it
is stopped, so run it only where the process owner agrees: a replica, a
test gateway, the HDB or RDB query clients use; not the critical path, and
not a primary tickerplant (it would log every feed message).

```
kdbmig run capture listen start --kdb host:port --log /path/on/kdb/host/kdbmig_listen.log --seconds 86400
kdbmig run capture listen stop  --kdb host:port      # at the end; checks every handler is as before
kdbmig run capture listen fetch --kdb host:port --log /path/on/kdb/host/kdbmig_listen.log --out kdbmig_listen.log
kdbmig run workload report --logs kdbmig_listen.log --out workload
kdbmig run workload select --candidates workload/candidates.jsonl --min-count 10 --out queries.jsonl
```

The plugin does all of it over the kdb+ connection it already has: it
writes the listener script on the kdb+ host, loads it, and fetches the log
back. With `--seconds` the listener stops itself at the first message after
the deadline, so it never outlives the window even if the session that
started it is gone. Stopping puts back exactly what was there (handlers the
process did not have are removed, not replaced) and checks it. Where the
plugin cannot connect, `capture script --kind listen` writes the script for
the owner to load by hand.

**What you get:** `WORKLOAD.md` with every distinct query shape (dates,
symbols and other literals templated, so one shape covers all its
parameters), how often it ran, by whom, its timing and errors; and every
client, with its role read from what it sends: publisher (async `.u.upd`),
subscriber (`.u.sub`), query client. Published data is never written to the
log: large arguments are summarised as `<type count>`.

### 0. Capture: get everything from kdb+

**You decide** how the plugin reaches kdb+:

| Path | Choose it when | What happens |
|---|---|---|
| A. Over IPC | the plugin's machine can connect to kdb+, and the network can carry the data | the plugin connects and collects everything itself |
| B. IPC + on-host export | kdb+ is reachable, but moving the HDB over the network is too slow | schema, functions and query results over IPC; the data exported on the kdb+ host with one command |
| C. On the host only | no network path from here to kdb+ | one command on the kdb+ host; you copy its output directory over |
| D. Your own export | you already export Parquet (PyKX, arrowkdb, your own job) | schema and functions captured; your Parquet is used as is |

Over IPC (paths A, B, D):

```
kdbmig run capture discover  --kdb kdbhost:5010 --out .
kdbmig run capture attach    --functions functions --queries queries.jsonl
kdbmig run capture reference --kdb kdbhost:5010 --queries queries.jsonl --out reference
kdbmig run capture export    --kdb kdbhost:5010 --out /data/import/export --workers 4
```

**Large exports.** The export resumes: if it stops (a network drop, a
restart), run the same command again and only the pages not yet on disk are
fetched; each page is written whole or not at all. A part whose row count
changed in kdb+ since it was written starts over, and `--restart` redoes
everything. `--workers N` exports partitions over N connections at once;
each is a query running on your kdb+, so agree N with its owner and prefer
a replica. The on-host script resumes the same way (a part is done once its
marker is written after its CSV), and several q processes can share a large
HDB with `-tables`.

If kdb+ runs with TLS (`-E 1` or `-E 2`), use `--kdb tcps://kdbhost:5010`.
The plugin reads the same settings a q client does (KX's
[TLS page](https://code.kx.com/q/kb/ssl/)), so a q client's environment
works as is:

| Your kdb+ | Set in your shell |
|---|---|
| Certificate from a public CA | nothing |
| Certificate from a private CA | `KX_SSL_CA_CERT_FILE=/path/ca.pem` (or `KX_SSL_CA_CERT_PATH`) |
| Also check the certificate matches the host name or IP | `SSL_VERIFY_SERVER=HOSTIP` |
| Self-signed demo server (no certificate check: never for production) | `SSL_VERIFY_SERVER=NO` |
| Requires a client certificate (`SSL_VERIFY_CLIENT=YES`) | `KX_SSL_CERT_FILE` and `KX_SSL_KEY_FILE` |

`KX_`-prefixed names win over plain ones, as in q. The client certificate
is read only as `KX_SSL_CERT_FILE`, because OpenSSL and Python read a plain
`SSL_CERT_FILE` as a CA bundle. With a remote runner, `kdbmig` passes these
settings and `KDB_USER`/`KDB_PASSWORD` on stdin; the files must exist on
the runner.

On the kdb+ host (paths B, C, D), the plugin writes `kdbmig_capture.q` and
gives you the command, for example:

```
q kdbmig_capture.q -db /path/to/hdb -out /path/to/capture -queries queries.jsonl
```

**You provide** the list of q queries to migrate, from gateway code,
dashboards and scripts. The agent builds `queries.jsonl` from it with you;
`attach` adds the source of every q function each query calls.

**What you get:** every table's `meta` (q types and attributes), partitions
and row counts, every q function's source, the data, and the kdb+ result of
every query, which becomes the ground truth for validation. A query that
returns a dictionary (`exec ... by`, the pivot idiom) is turned into a
table by fixed rules, and the shape is recorded for the translator.
Capture only reads; the one exception is a query that itself writes (an end
of day job), which the agent flags and runs only on a copy (a scratch q
process loading the same HDB), or validates against the job's past output.
A query that mixes history with today's data is referenced for its history
only; its live part is checked by the shadow comparison during the parallel
run. For entitlement-filtered queries, `reference --as-user` captures what
a given user sees (password from `KDB_PASSWORD_<USER>`), the ground truth
for that user's row filters.

### 1. Assess: plan the QuestDB schema

```
kdbmig run assess --source /data/import/export --copy-root /data/import --meta meta --out . --live trade,quote
```

The script plans every table: the designated timestamp (a q timestamp, or a
time-of-day column combined with the partition date), partitioning from
rows per day, the row order of the export, and per column the QuestDB type
and the conversion. It writes `assessment.md`.

An HDB parted on sym exports each date sym by sym, so every file spans the
whole day. Loading those files in turn makes QuestDB merge each one into
the day already loaded. For a table with 5M rows or more on a date, stage
therefore rewrites each date in time order first (a stable sort, so rows
with equal timestamps keep the export's order), and the load appends.

`--live` names the tables a tickerplant publishes, which the bridge will
write during the parallel run. They are partitioned by DAY at most,
whatever their volume: a refill after a bridge outage drops and reloads one
day, and tickerplant rows have no unique key that deduplication could use
instead.

Every table gets a designated timestamp, as QuestDB recommends (a table
without one has no WAL, no partitions and no deduplication). Reference and
state tables with no time column of their own, such as instruments or
accounts, get `as_of`: when that snapshot was loaded. Translations never
return it, since q has no such column; with `"dedup_keys": ["as_of", "sym"]`
a reload of the same snapshot replaces its rows.

**You decide**, with the agent: which timestamp each table is keyed on, SYMBOL
or VARCHAR for high-cardinality symbols, partitioning, which tables to skip,
and whether your queries rely on the export's row order. Decisions go in
`overrides.json` and are kept across reruns:

```json
{"tables": {
  "trade": {"designated": "time", "partition_by": "DAY",
            "columns": {"sym": {"index": "posting"}, "orderId": {"target": "VARCHAR", "conv": "copy"}}},
  "audit": {"skip": true}}}
```

### 2. Load and verify

```
kdbmig run stage --manifest manifest.json
kdbmig run load --manifest manifest.json --replace          # --dry-run prints the SQL
kdbmig run verify_load --manifest manifest.json --json verify.json
```

`stage` rewrites only what QuestDB cannot read directly (q CSV, guids,
nullable small integers, lists), into a separate directory. `load` creates
each table and fills it server side with `INSERT INTO ... SELECT FROM
read_parquet(...)`, in source order. **Proof:** `verify_load` reduces every
column of the export and of QuestDB to the same statistics (exact checksums
for integers and timestamps) and must print `VERIFY OK`.

### 3. Translate

`/kdb-to-questdb:translate` starts translator agents in batches. Each writes
`translations/<id>.sql`, tries it on the loaded tables, and never sees the
expected results. Where SQL cannot express the q (a loop that carries state
from row to row, a job that writes a table) and the function source was
captured, it writes a Python port, `translations/<id>.py`, instead. Without
the source, or when the q talks to other processes, it marks the query
`--skip` with the reason rather than guess.

Translations are idiomatic QuestDB, not generic SQL: `SAMPLE BY` for q's
`xbar` buckets, `LATEST ON` for the last row per key, TICK intervals for
time windows, `ASOF`/`WINDOW`/`HORIZON` joins where they fit, bind
parameters in ports. `kdbmig run idioms translations` checks every file and
sends back what falls short; a translation keeps a generic form only with a
comment saying why (a q bucket that merges dates, a "last" on a column that
is not the designated timestamp). The `questdb` skill is required for this.

**You review** every Python port before validation: it is code that runs
against your QuestDB, and a port that writes creates its own table.

### 4. Validate

```
kdbmig run harness --queries queries.jsonl --translations translations --reference reference --params params.json --out runs/1
```

**Proof:** every translation runs on QuestDB and its result is compared with
the kdb+ result, row by row, in order (rules in
[How validation works](#how-validation-works)). Failures go back to the
translators with the first differing row, for up to three rounds. What is
left is classified (translation error, reference not following q, needs
you) in `REPORT.md`.

**During the parallel run** (the bridge in step 5 feeding QuestDB live), a
scheduled shadow comparison keeps checking:

```
kdbmig run shadow --kdb gateway:5010 --queries shadow.jsonl --translations translations --out shadow --every 15m
```

Each run fixes a settled window (ending a couple of minutes before now, so
ticks in flight are left out), runs each query on kdb+ and its translation
on QuestDB over that same window, and compares them with the harness's
rules. Queries name the window with placeholders (`{shadow_date}`,
`{shadow_to}`, `{shadow_to_time}` for time-of-day columns), written as q
literals on the kdb+ side and SQL literals on the QuestDB side. Drift is
written per run, appended to `shadow/history.jsonl` and journaled; the exit
code says whether the last run drifted, for cron or a monitor.

### 5. Replay: replace the tickerplant

```
kdbmig run replay --manifest manifest.json --tables trade,quote --from 2026-07-01T09:30 --to 2026-07-01T10:00 --views views.sql
```

Publishes a window of ticks to new live tables over QWP, as your feed
handlers would, builds the materialized views that replace RDB-side state,
and **proves** the live tables equal the loaded history row by row.

| kdb+ | QuestDB |
|---|---|
| feed handler calling `.u.upd` | QWP sender in the feed handler |
| tickerplant and its log | the WAL, durable on commit |
| RDB | the same table; the latest partition is queryable as data lands |
| HDB and end of day write-down | partitions roll by timestamp; `TTL` for retention |
| gateway routing RDB and HDB | not needed: one table spans today and history |
| RDB or CEP state | materialized views (`SAMPLE BY`, `EXPIRE ROWS KEEP LATEST`) |

**Parallel run.** Before your feed handlers switch, QuestDB can run
alongside kdb+ on the live feed:

```
kdbmig run bridge --tp tphost:5010 --manifest manifest.json --catch-up-from rdbhost:5011
```

The bridge subscribes to your tickerplant as an RDB does (`.u.sub`, then the
tickerplant's `upd` calls) and writes every update into the loaded tables
over QWP with the same conversions as the load: the timestamp is the
tickerplant's date `.u.d` plus the `time` column, exactly as your HDB will
store that day. End of day moves it to the next date. It is one more
subscriber, so agree it with the tickerplant's owner.

A subscriber only receives what is published after it subscribes. When the
day is already under way, or after a restart, `--catch-up-from` your RDB
fills the rest: the bridge subscribes, fetches from the RDB the rows newer
than the newest one QuestDB holds for today, and skips live rows already
written, so every row lands once. Without it the bridge says exactly from
when QuestDB is complete for the day, or which interval it missed, and
records it in `bridge_state.json`; the shadow comparison (step 4) then
compares only windows QuestDB fully holds, and the day can be refilled from
the HDB once it is written there (`capture export --partitions`, then
`load --append`; the replay skill has the steps). Stop it with SIGTERM to
the `pid` in its state file.

### 6. Dashboards

```
kdbmig run convert_dashboard my-dashboard.json -o dashboards --check
kdbmig run fill_translations map.json dashboards/my-dashboard.*.apply.json --set "Filters_sym='ABC'"
```

Layout, charts, tables, variables and refresh convert mechanically; each q
data source becomes a placeholder the translator fills; the agent applies
the result to your Web Console. On QuestDB 10.3 and later the console's
notebook dashboards take most KX components as they are: gauges, bullets,
treemaps, sankeys, sunbursts, graphs and point maps become panels, radars
and tree views custom ECharts charts, a KPI text a stat tile, grid formats
carry over, and KX selections and click actions become click to filter,
which re-runs every
cell using the clicked variable. For a 10.2 console, `--console 10.2` keeps
the earlier mapping, where those components fall back to tables.
`plugin/skills/dashboards/MAPPING.md` lists every KX component and how it
maps.

**From the TAQ migration.** This dashboard is the last step of the TAQ
migration in `examples/taq`. It is written in q against that HDB's
`trade`, `quote`, `exnames` and `master` tables. Its SQL runs on those tables as
the plugin loads them: `time` as `TIMESTAMP_NS`, prices and sizes as
`FLOAT`, `sym` indexed.

![A TAQ desk monitor converted from KX Dashboards, in the QuestDB Web Console](examples/taq/desk/taq_desk.png)

*An equities desk monitor for the TAQ HDB, written as a KX Dashboards
file, converted by the plugin and drawn by the QuestDB 10.4 Web Console.
The values are a synthetic week in the Daily TAQ format (fictional
tickers). It went through the same path as the TAQ migration: KX's
Parquet converter, then the plugin's assess, stage, load and verify with
the same overrides, giving the same table schemas. In the picture:*

- *the header shows the change on the previous close and the national best
  spread from each venue's latest quote;*
- *the KX Heatmap of movers became a treemap, and a click on a tile
  switches every cell to that symbol;*
- *the venue sizes are bids and offers at each venue's latest quote, with
  venue names from `exnames`;*
- *the bullets show volume against the average of the earlier dates in the
  HDB;*
- *time and sales is coloured by tick direction.*

The dashboard, its q, the SQL translations, the assessment and
the conversion report are in `examples/taq/desk/`. `load.sh` there builds
and loads the week, and `screenshot.py` imports the converted notebook into a
clean browser and takes this picture.

**An example, not from a migration.**
`examples/dashboards/desk_monitor/` is a second desk monitor. It was
written to show the conversion of components the TAQ data cannot feed, such
as an order book depth chart. It runs on tables of its own made by `seed.py`,
not on tables the plugin loaded.

### 7. Clients: what your applications become

The plugin does not change your applications; it tells their owners what
each one becomes and drafts the code. From the discover step's client list,
plus whatever you add:

| Today | In QuestDB |
|---|---|
| Feed handler calling `.u.upd` | A QWP sender in the same program, one row per tick, DEDUP keys so a resend does not duplicate |
| Subscriber (`.u.sub` and an `upd` callback) | Polling over QWP with `kdbmig/subscribe.py`: each new row handed over once, including late and same-timestamp rows within a lookback window. QuestDB has no push: latency is the poll interval |
| Query client | The validated SQL, over QWP with bind parameters |
| Query client of a user with entitlements | The same SQL on the row-filtered views (`rls_<table>`, step 8): it fails until those exist, never falls back to the whole table |
| BI tools | PGWire |
| Gateway | Usually not needed: one table spans today and history |

Python code for each is in `plugin/skills/clients/SKILL.md`; other
languages use QuestDB's QWP clients (Java, C/C++, .NET, Go, Rust, Node.js).
Each plan goes to `clients/<name>.md` and the journal.

### 8. Permissions (QuestDB Enterprise)

```
kdbmig run capture permissions --kdb kdbhost:5010 --out .
kdbmig run permissions plan --spec permissions.json --out permissions.sql
kdbmig run permissions apply --spec permissions.json
kdbmig run permissions entitlements --spec permissions.json
kdbmig run permissions verify --spec permissions.json
```

Capture reads the user names of the kdb+ `-u`/`-U` file (on the kdb+ side;
passwords never leave it) and the source of the custom `.z` handlers that
check users and queries. The agent turns those, and the entitlement tables
they read, into `permissions.json`, which **you review**: users, groups,
service accounts, endpoint and table or column grants, row filters, and
every rule with no QuestDB equivalent (time-of-day limits, throttling,
calls to an external entitlement service) listed for a person.

Row filters follow QuestDB's row-level security recipe: one view per
filtered table, `rls_<table>`, returning the rows whose filter column is in
the caller's entitlements (`current_user()` against `rls_entitlements`,
the copy of the kdb+ entitlement table, refreshed with `permissions
entitlements`). Users under a filter read `rls_<table>`, never the table.

**Proof:** `verify` checks every grant against `SHOW PERMISSIONS`, flags any
principal that could read a filtered table directly, and for each entitled
user logs in as a temporary service account holding that user's
entitlements: it must see exactly the allowed rows and no base table.
Passwords are not migrated: users are created without one, and the
administrator sets passwords or external authentication.

### 9. Finish: export the schema

```
kdbmig run cleanup            # lists the migration's scratch objects; --drop on your yes
kdbmig run export_schema --out schema.sql
kdbmig journal render
```

Everything the plugin creates for checking (replay's live tables, copies a
port writes to during validation) is named `kdbmig_`, so `cleanup` finds
all of it and nothing else. `export_schema` writes `SHOW CREATE DATABASE
INCLUDE ALL` as a replayable SQL file: tables, views and materialized views
in dependency order and, on QuestDB Enterprise, the users, groups, service
accounts and grants, without the `kdbmig_` objects. QuestDB prints column
names that are SQL keywords bare and then rejects its own statement, so
every column name is quoted, and every table statement is replayed under a
scratch name before the file is written. It holds no data and no
passwords. REPORT.md is brought up to date with the steps after
validation. With `schema.sql`, `MIGRATION_LOG.md` and `REPORT.md` you have
the target, how every object got there, and the proof.

### Connecting to QuestDB

`host` in `kdbmig.json` is `host:port` or a QWP connect string, the one
QuestDB's clients take. The scripts use it for REST and for QWP:

| Setup | `host` |
|---|---|
| Open source, local | `localhost:9000` |
| TLS with a public certificate | `wss::addr=db.example.com:9000;` |
| TLS with a private CA | `wss::addr=db.example.com:9000;tls_roots=/path/ca.pem;` |
| Self-signed demo instance (no certificate check: never for production) | `wss::addr=10.0.0.5:9000;tls_verify=unsafe_off;` |
| Enterprise with failover | `wss::addr=node-a:9000,node-b:9000;` (REST uses the first node) |

Set `QDB_TOKEN` (an Enterprise token for a service account that can read
and, for loading, create and insert) or `QDB_USERNAME` and `QDB_PASSWORD` in
your shell. With a remote runner `kdbmig` passes them to the script on
stdin, never on the SSH command line; `kdbmig info` shows the settings with
secrets masked.

### QuestDB Enterprise permissions

The plugin runs as one principal; a service account with a token is the
simplest. These are the minimal grants, checked on QuestDB Enterprise with a
service account per step holding only them:

| Step | Grants |
|---|---|
| Every step | `HTTP` (REST, the Web Console, and QWP on port 9000). An account without an endpoint permission cannot connect at all |
| load | `CREATE TABLE`. An account owns the tables it creates: it can insert, drop them for `--replace`, and call `wait_wal_table()`; `DEDUP` keys at creation need nothing more. `read_parquet()` needs no permission. Reloading a table another account created needs `DROP TABLE` on it |
| verify_load, harness, qsql, fill_translations | `SELECT` on the loaded tables (nothing more for the account that loaded them) |
| replay | `CREATE TABLE`, `CREATE MATERIALIZED VIEW`, and `SELECT` on the history tables it copies (`CREATE TABLE ... (LIKE ...)`); without it the source "does not exist" |
| Python write-back ports | `CREATE TABLE` |

```sql
CREATE SERVICE ACCOUNT kdb_migration;
GRANT HTTP TO kdb_migration;
GRANT CREATE TABLE TO kdb_migration;
GRANT CREATE MATERIALIZED VIEW TO kdb_migration;
ALTER SERVICE ACCOUNT kdb_migration CREATE TOKEN TYPE REST WITH TTL '30d';
```

Put the token in `QDB_TOKEN`. The replay's QWP ingestion was checked as SQL
`INSERT` into the account's own tables, not with the sender as a
minimal account. The permissions step (`permissions apply` and `verify`)
grants permissions to other accounts, so the principal running it needs the
grant option on what it hands out (`GRANT DATABASE ADMIN TO ... WITH GRANT
OPTION`, or each permission `WITH GRANT OPTION`); `DATABASE ADMIN` without it
is not enough.
Granting `DROP VIEW` database-wide is `GRANT DROP VIEW ON ALL TABLES`.

---

## Results

Three different schemas, all run through the same generic scripts.

**NYSE TAQ** (KX's public benchmark, `tiny` size, one day: 759,435 trades,
9,168,839 quotes, 84 q queries):

| What | Result |
|---|---|
| Load through the generic pipeline | every column verified against the Parquet export |
| Blind translation of the 84 q queries (the agent saw no other engine's translation and no reference output) | 67/84 against KX's DuckDB outputs; **84/84** against the reference corrected to q semantics, with no fix needed (`v0-blind.psv`). The idiom check later sent back 12 that built time buckets with `timestamp_floor`; rewritten with `SAMPLE BY` (`v1.psv`), **84/84** again |
| Held-out set: 21 new q queries written for this project (`heldout/`) | 21/21 with the skill, 21/21 without |
| The same translations against q itself, on PeachQ (`tests/peachq/taq/run.sh`, a one-off check, not in CI): KX's q queries and ours run on PeachQ, the translations on QuestDB, over the same data (all Z trades of the day; quotes cut to three time windows that cover every time filter) | **84/84** (`v1.psv`) and **21/21** (`heldout-skill.psv`), with no DuckDB in between |
| KX's own DuckDB reference outputs | **17 of 84 depart from the q queries** (pivot column names, NaN from 0/0, missing or unstable ORDER BY, a sum over reals done in double); 16 corrected in `scripts/duckdb_qsemantics.py`, the last compared at float32 tolerance |
| Tick replay over QWP, 09:30 to 10:00 | 1,220,923 ticks in 7.4 s from one Python sender; live tables identical to history row by row, in order; materialized views populated |
| Index variants (posting, `/*+ no_index */`, covering) | 84/84 identical results in all three (`results/index-experiment-table.md`) |
| KX Dashboards fixture | two notebooks; 10 of 11 cell queries translated and run |
| KX dashboard with one widget of each component the 10.3 console can draw (`tests/dashboards/panels.kx.json`), on QuestDB 10.4.0 over synthetic data | 14 of 14 translated queries run; every gauge, bullet, treemap, radar, sankey, sunburst, graph, map, stat, tree, horizontal bar, bubble and donut cell drawn, through `apply_notebook_state` and through the import file alike (render reports read back over the QuestDB MCP server 0.6.0); the Trade widget stays a gap |
| Scale: TAQ `small`, one day, 104.3M quotes in 20 sym-sorted files, on one 4 vCPU machine (`results/scale/`) | every column verified; staged in time order in 97 s and loaded in 111 s (the same files loaded sym by sym took 38 minutes). QuestDB-side timings of the plugin's own steps, not a benchmark |

**Synthetic export 1** (`tests/synthetic`): every scalar q type, SQL keyword
column names (`order`, `group`, `value`), nulls everywhere, guid, unsigned
byte, raw q months, q time/minute/second, integer and float lists, an HDB
parted on sym over three dates, a reference table, a q CSV export without
`meta`. Load verified; blind translation **9/9**; replay identical.

**Synthetic export 2** (`tests/schema2`), built to be unlike TAQ and unlike
export 1: an order book in **month** partitions with price and size arrays
(some empty), stored in receive order, not time order; fills written with
**raw q epochs** (timestamps as ns since 2000, dates and months as integers,
datetimes as float days), unique order ids, a symbol-list column; a q CSV
with commas, quotes, newlines and Unicode inside strings, `0w` and null
dates, columns named `limit`, `date`, `user`, `index`; durations that are
negative or longer than a day; an empty table; two q functions that SQL
cannot express (a running exposure per user that resets at the user's
limit, and an end of day job that writes it to a table). Load verified;
blind translation **11/11 plus the one correct SKIP**: 9 queries as SQL,
the two functions as Python ports (the end of day job passes when run
twice, so reruns do not duplicate rows), and a call to a q function whose
body is not available, which the translator refused to guess; replay
identical.

What the numbers say: a capable model that checks its own work translates
q well, with or without the skill. The value is in the verification loop.
The harness found that the obvious reference (KX's DuckDB translations,
which the benchmark requires to match q output) departs from q semantics in
17 of 84 queries, and the one translation we "fixed" to match it (a sum
over a real column, query 62) was right before the fix: q's `sum` over
reals returns a real (code.kx.com/q/ref/sum), so the native QuestDB FLOAT
sum is the faithful translation and DuckDB's double sum is the departure.
A migration that trusts an unverified reference turns correct translations
into wrong ones. On the load side, the column verifier and the
replay comparison caught defects that all loaded the right number of rows
(see [What we found](#what-we-found)).

---

## How it works

```
 kdb+ (customer)                 this plugin                                QuestDB
 ---------------------           ------------------------------------       -----------------
 a day of messages          -->  kdbmig_listen.q (optional, replica)
 (queries, clients)              workload.py    query shapes,     (script)
                                                client roles
 tables, meta, functions,   -->  capture.py     over IPC, or      (script)
 query results, users            kdbmig_capture.q on the kdb+ host
 export (Parquet / q CSV)   -->  assess.py      plan schema       (script)
                                   review decisions with a person (model)
                                 stage.py       fix what read_parquet
                                                cannot read       (script)
                                 load.py        CREATE + INSERT ... SELECT
                                                FROM read_parquet (script) --> tables
                                 verify_load.py every column vs the
                                                export            (script) <-- stats
 q queries + functions     -->  q-translator   q -> SQL or Python,
                                                blind             (model)  <-- trial queries
 captured q results         -->  harness.py     row by row diff   (script) <-- query results
                                 fix rounds     failure records
                                                -> translator     (model)
 tickerplant feed           -->  replay.py      QWP publish, views,
                                                live vs history   (script) --> live tables
 live tickerplant           -->  bridge.py      subscribe, write
                                                over QWP          (script) --> loaded tables
 gateway (live queries)     -->  shadow.py      same window on
                                                both, on a timer  (script) <-- query results
 KX Dashboards JSON         -->  convert_dashboard.py, fill_translations.py --> notebooks
 client applications        -->  clients skill  plan + code per
                                                client            (model)
 user file, .z handlers,    -->  permissions.py users, grants,
 entitlement tables                             row filters       (script) --> Enterprise ACL
                                 export_schema.py SHOW CREATE DATABASE      <-- schema.sql
```

| Step | Who | Gate to pass |
|---|---|---|
| Discover (optional) | listener on a replica, script | owner agrees; `WORKLOAD.md` reviewed |
| Assess | script plans, model and person decide | person agrees with `assessment.md` |
| Load | scripts | `VERIFY OK`: every column matches the export |
| Translate | q-translator agent | every query has a SQL file or an explicit skip |
| Validate | harness script, translator for fixes | `PASS` per query against kdb+ output |
| Replay | script | `RESULT OK`: live tables identical to history |
| Parallel run | bridge and shadow scripts | no drift between kdb+ and QuestDB on live windows |
| Dashboards | scripts + translator | each data source runs; notebooks render |
| Clients | model drafts, owners change | a plan per client, reviewed |
| Permissions | model writes the spec, person reviews, script applies | `verify` passes as each user |

---

## Files and formats

| File | Written by | Content |
|---|---|---|
| `kdbmig.json` | you | QuestDB endpoint, optional remote runner |
| `inventory.json` | capture | tables, partitions, row counts, q functions |
| `meta/<table>.csv` (or `.txt`) | capture | `meta` of each table: q types and attributes |
| `functions/<name>.q` | capture | source of each q function |
| `manifest.json` | assess | tables, files (path, partition date, rows, staged path), designated timestamp, partitioning, source order, per column: name, q type, attribute, Arrow type, QuestDB type, conversion, index, restage step, notes |
| `overrides.json` | you | decisions that change the plan |
| `assessment.md` | assess | the plan in readable form |
| `queries.jsonl` | you | `{"id", "q", "ordered", "description"}` per query; `ordered: false` when q's result has no defined order |
| `params.json` | you | q variable values: strings, numbers, lists, or `{"raw": "..."}` inserted as is; used as `{name}` in SQL |
| `reference/<id>.csv` | capture | kdb+ result of each query |
| `translations/<id>.sql` | translator | SQL, with leading `--` comment lines as notes (stripped before running), or `--skip <reason>` |
| `translations/<id>.py` | translator | Python port for q that SQL cannot express: `run(db, params)` returns q's result; a write-back port also sets `RESULT_SQL`, which the harness reads after running it twice |
| `runs/<n>/results.jsonl`, `summary.json` | harness | one record per query; counts per status |
| `verify.json` | verify_load | per table and column, any statistic that differs |
| `views.sql` | you | materialized views for replay, `{prefix}` for the live table prefix |
| `journal.jsonl`, `MIGRATION_LOG.md` | every script, `kdbmig journal` | every action and decision, with inputs, outputs, notes and results; the log is the readable form |
| `workload/` | workload | query candidates, clients and their roles, `WORKLOAD.md` |
| `clients/<name>.md` | agent | replacement plan and code for each client application |
| `permissions/`, `permissions.json`, `permissions.sql` | capture, agent with you, permissions | kdb+ user names and handler source; the reviewed mapping; what is applied |
| `bridge_state.json` | bridge | per day and table: where QuestDB is complete from and the gaps (`coverage`), rows and messages (kept across restarts), last timestamp; the bridge's `pid`; a clean stop or not |
| `shadow/` | shadow | each run's results on both sides; `history.jsonl` |
| `schema.sql` | export_schema | the final QuestDB schema (and access control on Enterprise), column names quoted, every table checked to replay, no `kdbmig_` scratch objects |

Load conversions in the manifest (`conv`): `copy`, `cast`, `date_plus`
(time of day times its unit, plus the partition date), `scale` (to
nanoseconds), `q_epoch_ns`, `q_epoch_days`, `q_epoch_months`, `q_datetime`
(raw q integers and floats counted from 2000.01.01), `u8_from_i8` (q bytes
are unsigned), `uuid`, `list` (restores empty arrays).

Type mapping in short (full table in `plugin/skills/kdb-to-questdb/SKILL.md`):

| q | QuestDB |
|---|---|
| boolean | BOOLEAN (no null in either) |
| guid | UUID |
| byte | SHORT (q bytes are unsigned) |
| short | SHORT, or INT when it has nulls (QuestDB SHORT has no null) |
| int, long | INT, LONG |
| real, float | FLOAT, DOUBLE |
| char | SYMBOL |
| symbol | SYMBOL; VARCHAR when mostly unique (ids) |
| string | VARCHAR |
| timestamp | TIMESTAMP_NS |
| date, month | DATE |
| datetime | TIMESTAMP |
| timespan, time, minute, second | TIMESTAMP_NS when a time of day with a partition date; else LONG ns (timespan) or INT in its unit |
| numeric lists | DOUBLE[] |
| symbol lists | VARCHAR in q form (`` `a`b ``) |
| `p#`, `g#`, `u#` on a symbol | posting index |

---

## How validation works

**Load** (`verify_load.py`). The export is reduced to statistics after the
same conversions the load applies, and compared with the same statistics
computed in QuestDB: row count; per column the non-null count; for integers
and temporals an exact checksum (sum of x / P and of x % P with
P = 2^31 - 1, which cannot overflow and changes when any single value
changes); float sums, minimum and maximum; distinct symbols; total string
length; array lengths, element counts and sums.

`verify_load.py`, `harness.py` and `qsql.py` read QuestDB's side over QWP, not
REST: REST's JSON and CSV print an infinite double as null or an empty
cell, which would hide the difference between a q `0w` and a null.

**Queries** (`harness.py`, rules from KX's `compareOutput.q` plus
normalisation):

- same row count; same column names in any order;
- cells compared in row order, unless the query is unordered (then as
  multisets); an ordered mismatch that matches as a multiset is reported as
  `ORDER`, not `FAIL`;
- floats equal within 5e-5 absolute or 1e-6 relative;
- temporals in q form (`2026.07.01D09:30:00.000000001`, `2026.07.01`,
  `2026.07m`, `0D09:30:00.000000001`, `09:30:00.000`, `09:30`) and ISO form
  compare as (date, time of day); a value without a date (q time, timespan,
  minute) matches the same time of day on any date, because q returns
  `time` as a timespan where QuestDB holds date plus time; a dateless span
  also matches a plain integer of the same nanoseconds (durations kept as
  LONG);
- booleans `true`/`false` equal `1`/`0`; q nulls, `nan` and empty cells are
  null; `0w`, `inf` and `Infinity` are infinity, never equal to a null; a
  newline inside a value compares equal to `\n`.

Statuses: `PASS`, `ORDER`, `FAIL` (with the first differing row from both
sides), `ERROR` (QuestDB rejected the SQL), `MISSING`, `SKIP`, `NOREF`.

**Replay** compares each live table with history for the window, in order,
with the same comparison.

---

## What we found

### In QuestDB 10.2 (worked around in the scripts; probed 2026-12-02)

| Behaviour | Effect if not handled |
|---|---|
| `read_parquet` reads nulls in bool, int8, int16 as false/0 | q nulls silently become values |
| `read_parquet` rejects 16-byte fixed binary (guids) | load fails |
| `read_parquet` reads `list<int64>` with wrong values, no error | corrupted arrays |
| `read_parquet` reads an empty list as `[null]` | `[]` becomes a one-element array |
| `read_parquet` reads time64/duration as raw LONG, time32 as INT | units must be applied by the load |
| `INT * INT` in SQL stays 32-bit and overflows silently | q `time` (ms) scaled to ns was wrong on first load |
| an infinite double (`0w`) is stored and aggregates as infinity, but `x IS NULL` is true in WHERE and projections while `CASE WHEN x IS NULL` says not null, and REST's JSON/CSV print it as null (QWP returns it as infinity) | sentinel logic and output differ from q; REST clients see a null |
| the CSV export writes a newline inside a value as `\n` | naive diffs fail |
| `sym = 'X' AND sym IN (SELECT ...)` on an indexed SYMBOL drops the equality and returns every row the sub-query matches; the reverse order is correct, and so is the same filter through a view (probed 2026-12-03; fixed in the new planner, questdb/questdb#7710, not released yet) | wrong results; the idiom check rejects the pattern |
| `SHOW CREATE TABLE` / `DATABASE` print column names that are SQL keywords bare (`limit DOUBLE`), and the same server rejects the statement (probed 2026-12-03) | `schema.sql` would not replay; export_schema quotes every column name and replays each table |
| `wait_wal_table()` is one query, and QuestDB cancels queries after 60 s by default | a 104M-row load was reported failed while it was still being applied; the scripts poll `wal_tables()` |
| `SAMPLE BY` and `timestamp_floor` align buckets to the epoch, q's `xbar` on a time of day to midnight: they agree only for strides that divide a day | `7 xbar` buckets would start at 09:25 instead of 09:27; the translator aligns those explicitly |

### In our own first versions (each caught by the checks)

Row counts were right in every case below; only the column verifier, the
harness or the replay comparison showed the problem.

- the INT overflow above, in two conversions (q time and raw q dates);
- empty lists loaded as `[null]` (found by replay, then added to the
  verifier, which had not checked arrays);
- files with the same name in two partitions staged to the same path (the
  row count gate caught that one);
- a verifier based on min, max and float sums missed a +1 on one long and a
  one hour shift on one timestamp; it now uses exact checksums;
- unique order ids planned as SYMBOL in a small table.

### In the published DuckDB reference

KX's DuckDB translations of their own TAQ benchmark depart from the q
queries in 17 of 84 cases: `.pvt.pivot` names columns by the bare value,
DuckDB gives NaN for 0/0 where q gives a null that `avg` skips, several
queries have no ORDER BY or an unstable one, one sorts by value where q
keeps table order, and one (62) sums a real column in double where q's
`sum` returns a real accumulated in single precision. The first 16 are
corrected in the reference; for 62 a double reference cannot reproduce
single-precision accumulation, so it is compared at float32 tolerance
(`float_rel` 1e-4). KX's `compareOutput.q` misses the NaN cases because a q
null compares less than any number. Details and evidence in `PROGRESS.md`.

### About order

QuestDB returns rows in designated timestamp order, ties in insertion
order. A plain q select returns table order, which for an HDB parted on
sym (`p#`) is sym then time within each date. Loading in export order and
adding `ORDER BY sym, time` where q returns table order reproduces q
exactly. If an export is sorted neither way (the order book in schema 2),
q's order cannot be rebuilt; assess says so, and the translator asks which
order consumers rely on. Also, an export's order is not always the order
of the kdb+ tables the queries run on (KX's TAQ Parquet is sym-sorted, the
benchmark's q tables are time-sorted), so the assess step asks.

---

## Tests and how to reproduce them

Every push to `main` and every pull request runs the unit tests, the four
end to end suites, the subscriber test and the suite against q processes
on PeachQ on GitHub Actions, against QuestDB 10.2.0 in Docker
(`.github/workflows/tests.yml`). The Enterprise
permissions test and the TAQ benchmark stay manual: they need an Enterprise
instance and a large download.

### End to end suites (any QuestDB 10.2 with a writable copy root)

```
bash tests/synthetic/run.sh /path/to/copy_root [host:9000]
bash tests/schema2/run.sh   /path/to/copy_root [host:9000]
bash tests/capture/run.sh   /path/to/copy_root [host:9000]
```

The first two generate their export (a few MB), then run assess, stage,
load, verify_load, the harness with the committed blind translations, and
replay, and exit 0 only if every step passes (`SYNTHETIC OK`,
`SCHEMA2 OK`).

The third starts from capture. `tests/capture/fake_kdb.py` stands in for
kdb+: it serves a small HDB over IPC and answers exactly the q that
`capture.py` sends, as KX's documentation defines each expression
(anything else gets a kdb+ error). The HDB has a date-partitioned table
with `p#sym` and nearly every q type, nulls included, whose latest
partition is empty (so `meta` cannot type its string column, as the `meta`
page warns); a splayed table keyed on a q time of day; an in-memory table
with strings, an empty nested item and old dates; and a function that
calls a namespaced one. Capture discovers it, attaches function source,
captures five references and exports 15 pages per partition over three
connections; two pages are then deleted and one damaged, as an interrupted
export would leave them, and a rerun must fetch exactly those three; then
assess, stage, load, verify_load and the harness run on what capture wrote
(`CAPTURE OK`). The shadow comparison then runs twice over a fixed window:
it must find no drift, and after one row is inserted in QuestDB only, it
must report both queries (and exit 1). Last, the final schema is exported
with `export_schema`.

```
bash tests/bridge/run.sh /path/to/copy_root [host:9000]
```

loads a day of history as usual, then `tests/bridge/fake_tp.py` stands in
for a tickerplant as KX's documentation of `u.q` and `tick.q` describes it:
`.u.d`, `.u.sub` answering `(table; schema)`, `upd` calls with tables whose
`time` is the time of day, `.u.end` between two days, and publishing that
starts before the next `.u.sub` is answered. QuestDB must then hold exactly
the published rows of both days (timestamps `.u.d` plus time of day), with
the history untouched; a day dropped and refilled from the HDB's copy
(`load --append`) must give the same rows; a restart must warn of the gap
from the newest row QuestDB holds; and with the day under way (a batch
published before the bridge subscribed) a start without a catch-up must
report from when QuestDB is complete, while a start with `--catch-up-from`
must leave every row in QuestDB exactly once (`BRIDGE OK`).

```
uv run tests/clients/test_subscribe.py [host:9000]
```

checks the subscriber replacement against a QuestDB: rows published after
it starts are handed over once each, in order, including a row sharing a
timestamp with one already seen and a row arriving late with an older
timestamp; rows already there at start, and rows later than the lookback,
are not.

The references in these suites are computed by the generators in plain
Python following q semantics, and written in q's CSV text formats. No KX
code is used. They are our reading of q, not output of a q process, so
they test the pipeline and the translator against our understanding of q;
a misunderstanding shared by the generator and the translator would not be
caught (both come from the same model). `tests/peachq/crosscheck.py` gives
a second opinion: it rebuilds a suite's data in q, runs the suite's q on
PeachQ, an implementation of q written independently of this project, and
compares the results with the Python references under the harness's
rules. All 20 references agree, 9 synthetic and 11 schema 2 (`wavg`,
`xbar` on a time of day across dates, `like`, `within` on timespans, `lj`
onto strings with commas, quotes and newlines, infinities, `select by`,
`first each` over arrays, `aj`, and the two q functions ported to Python,
run from their q source); CI runs it after both suites. Schema 2's
month-partitioned table is given to PeachQ as one flat table with a real
`month` column, in the order a partitioned HDB returns rows, because PeachQ
0.92 does not take month partition values. Not covered: the function whose
source is withheld, which has no reference by design. Only references
captured from your own kdb+ system close the gap fully.

### Against real q processes, on PeachQ

```
bash tests/peachq/run.sh /path/to/copy_root [host:9000] [path/to/q]
```

runs the plugin against q processes instead of stand-ins, on
[PeachQ](https://github.com/peachq-org/peachq), an independent MIT
implementation of q (CI downloads a pinned release and checks its SHA-256;
locally, pass its `q` or set `PEACHQ`). PeachQ is not kdb+: this suite
tests the plugin's protocol work (IPC, logins, message handlers, the HDB
layout, the tickerplant protocol), not translation semantics. About 30 s.

- `gen.q` writes a date-partitioned HDB with a sym file (`pq_trade`,
  `pq_quote`, three days) and reference tables, one keyed and one with
  keyword column names. `hdb.q` serves it with `-U` logins and an access
  handler like many production HDBs have: admins run any q; traders may
  only call `.api` functions, as lists, and see only their entitled
  symbols. `tp.q` is a tickerplant that publishes deterministic ticks and
  keeps the day's rows, as an RDB does.
- Capture over IPC: discover, attach, references as admin and as an
  entitled user (her symbols only; calls the handler refuses recorded as
  her reference, including a call with no arguments), export, permissions,
  and the workload listener, after which the access handler must be the
  process's own again (a trader's free-form q refused).
- Assess, stage, load, verify_load and the harness on that export; then
  path C: `kdbmig_capture.q` over the HDB directory, whose CSV export must
  load, verify and give the same results.
- A segmented HDB (`gen_seg.q`: `par.txt`, four dates over two segment
  directories), captured over IPC and on the host: the same partitions and
  rows both ways, and the export loads and verifies.
- The bridge: a catch-up of the day so far from the tickerplant, live
  updates, a restart, and an end of day; QuestDB must hold exactly the
  tickerplant's rows of both days. Last, the shadow comparison over a
  window the bridge state covers (`PEACHQ OK`).

This suite found two bugs the stand-ins could not: the listener tested
which handlers a process had with ``key `.z``, which not every q fills (so
it could delete an access handler instead of restoring it), and per-user
capture could not send a call with no arguments (its `::`).

```
bash tests/peachq/taq/run.sh WORK path/to/q host:9000 /path/to/copy_root
```

is a one-off check of the TAQ translations against q itself, not run in
CI because it downloads about 4.6 GB from NYSE (the whole-market trade
file is filtered to Z symbols as it streams, so about 700 MB stays on
disk). The same data goes into PeachQ and, through the plugin's pipeline,
into QuestDB; KX's 84 q queries and the 21 held-out ones run on PeachQ, the
translations on QuestDB: 84/84 and 21/21 agree. PeachQ is still a second
opinion here, not ground truth.

### Unit tests (no QuestDB or kdb+ needed)

```
uv run --with numpy==2.5.5 python3 tests/unit/test_qipc.py
uv run --with numpy==2.5.5 python3 tests/unit/test_qipc_compressed.py
uv run --with numpy==2.5.5 python3 tests/unit/test_qipc_tls.py
uv run --with pyarrow==26.0.1 --with numpy==2.5.5 python3 tests/unit/test_journal.py
python3 tests/unit/test_workload.py
uv run --with pyarrow==26.0.1 python3 tests/unit/test_permissions.py
python3 tests/unit/test_idioms.py
uv run --with pyarrow==26.0.1 --with numpy==2.5.5 python3 tests/unit/test_shadow_coverage.py
uv run --with pyarrow==26.0.1 python3 tests/unit/test_time_order.py
python3 tests/unit/test_fill_translations.py
python3 tests/unit/test_convert_dashboard.py
```

The first decodes and encodes every byte example on KX's serialization
page. The second checks decompression against an independent
implementation: `tests/unit/compressed.json` holds eleven messages that
KX's Java client (javakdb, Apache 2.0) serialized with compression on
(long, byte, symbol, char and float vectors, runs longer than 255 bytes, a
table, a general list, a dictionary, and one incompressible message javakdb
sends plain), with a hash of the same values serialized without it. Every
message must decompress to exactly those bytes and decode to the generated
values, both directly and when a local socket replays the messages to the
client's `Connection` (handshake, framing by the compressed length, frames
arriving in pieces). `tests/unit/javakdb_fixtures/GenCompressed.java`
regenerates the file from a javakdb checkout. The third makes certificates
with `openssl` as in KX's TLS page and connects to a local TLS server that
speaks the kdb+ handshake: verification with a CA, without one, with
`HOSTIP` against certificates with and without the IP, a self-signed
server with and without `SSL_VERIFY_SERVER=NO`, the `KX_` prefix, a
server requiring a client certificate, and a plain client against a
TLS-only server. The fourth runs a script through `kdbmig run` and checks
the journal: the run's start and end, the script's own records (and none
of them left in its output), user and agent decisions, refusal of an
unknown actor, and the rendered `MIGRATION_LOG.md`. The fifth feeds
`workload.py` a listener log in `kdbmig_listen.q`'s format: one query
shape for the same query with other dates and symbols, identifiers with
digits left alone, publisher, subscriber and query-client roles, a reused
handle, errors, and selection that never takes publishes as queries.
`kdbmig_listen.q` itself, like `kdbmig_capture.q`, runs in the PeachQ
suite below. The sixth checks the permissions spec (unknown
principals, group members that are not users, malformed grants), the order
of the SQL plan, that a filtered table is never granted directly, and how
entitlements are read (groups expanded, CSV or a Parquet export). The
last two cover dashboards: translated SQL filled into the notebooks, with
highlight rules, formats, click bindings and panel roles pointed at the
columns each query returns; and the KX dashboard fixtures converted for the
10.3 and the 10.2 console, each payload checked against that console's
`apply_notebook_state` schema and each KX component checked to land on the
expected panel, chart or fallback.

To see the converted panels draw, seed a throwaway QuestDB 10.3 or later
(`python3 -I tests/dashboards/seed.py host:port`, which drops and recreates
its own tables), convert `tests/dashboards/panels.kx.json`, fill it with
`tests/dashboards/panels.translations.json`, and apply it through the
QuestDB MCP server or import the translated file in the console.

### Permissions on QuestDB Enterprise

```
QDB_TOKEN=... uv run tests/permissions/test_permissions.py "wss::addr=host:9000;"
```

Needs an Enterprise instance and an admin principal with the grant option.
It creates two small tables, three users in two groups and a service
account, and an entitlement export where a group grants rows to its
members; plan, apply, entitlements and verify must pass (each principal
sees exactly its rows); a second apply must refuse without `--replace`;
then two faults verify must report: a group granted the base table, and a
view with its filter removed. Everything it creates is dropped. Checked on
QuestDB Enterprise 4.1.

### TAQ benchmark

On an Ubuntu host with Docker (the results here used 4 vCPUs and 16 GB of
memory): `scripts/setup-playground.sh` (QuestDB,
uv, NYSETAQBenchmarks at a pinned commit), KX's data download and
`taqToParquet` for the `tiny` size, then:

| Step | Command |
|---|---|
| DuckDB reference (KX's runner) | `scripts/phase0-reference.sh`, `scripts/phase0-pivots.sh` |
| Reference corrected to q semantics | `scripts/phase0-qsem.sh` |
| Held-out references | `scripts/heldout-reference.sh` |
| Generic load, verify, both harness sets | `examples/taq/load-generic.sh` |
| timeBuckets dictionary | `examples/taq/load_timebuckets.py` |
| One translation set | `examples/taq/run-harness.sh v1` |
| Index experiment | `scripts/index-experiment.sh v1` |
| Replay with views | `replay.py ... --views examples/taq/views.sql` |

Long jobs write a `.done` or `.failed` marker; `scripts/waitfor.sh` waits
for them.

---

## Repository layout

| Path | Contents |
|---|---|
| `plugin/` | The Claude Code plugin |
| `plugin/skills/` | `migrate`, `discover`, `capture`, `assess`, `load`, `translate`, `validate`, `replay`, `dashboards`, `clients`, `permissions`, and `kdb-to-questdb` (type and query mapping knowledge) |
| `plugin/agents/q-translator.md` | The translator agent |
| `plugin/bin/kdbmig` | Runs scripts locally or over SSH |
| `plugin/scripts/` | `capture` (and `q/kdbmig_capture.q`), `workload` (and `q/kdbmig_listen.q`), `assess`, `stage`, `load`, `verify_load`, `idioms`, `harness`, `qsql`, `qpy`, `replay`, `bridge`, `shadow`, `convert_dashboard`, `fill_translations`, `permissions`, `export_schema`, `cleanup`, and the `kdbmig/` library (`subscribe.py` replaces a tickerplant subscriber) |
| `.claude-plugin/marketplace.json` | Marketplace entry for installing from this repository |
| `tests/synthetic/`, `tests/schema2/` | Fixture generators, blind translations, end to end runners |
| `examples/taq/desk/` | The TAQ migration's dashboard (the README picture): a desk monitor in KX Dashboards JSON over the TAQ tables, its SQL translations, the converted notebooks, a generator of a synthetic week in the Daily TAQ format, the load script and the screenshot script |
| `examples/dashboards/desk_monitor/` | A dashboard example on its own tables, not from a migration: an equities desk monitor as KX Dashboards JSON, its SQL translations, the converted notebooks, a seed for a synthetic trading day and the screenshot script |
| `tests/dashboards/` | A KX dashboard with one widget per component the 10.3 console draws as a panel, its translations, and a seed for a throwaway QuestDB |
| `tests/capture/` | Stand-in kdb+ over IPC and the end to end run from capture |
| `tests/bridge/` | Stand-in tickerplant and the bridge end to end, with a refill |
| `tests/peachq/` | A q estate (HDB with logins and an access handler, tickerplant) run on PeachQ, and the plugin end to end against it |
| `tests/clients/` | The subscriber replacement against a QuestDB |
| `tests/permissions/` | The access control mapping applied and verified on QuestDB Enterprise |
| `tests/unit/` | IPC decoder checked against the byte examples in KX's serialization docs, decompression against messages compressed by javakdb, TLS against a local server that speaks the kdb+ handshake, the migration journal, the workload report, and the idiom check |
| `.github/workflows/` | CI: the unit tests and end to end suites on every push and pull request |
| `examples/taq/` | TAQ as a plugin migration: overrides, views, parameters, assessment, verify report, dashboards fixture, runners |
| `translations/` | TAQ translation sets (`v0-blind`, `v1`, held-out with and without the skill) and the agents' notes |
| `heldout/` | The 21 held-out q queries, metadata, and their q-semantics DuckDB references |
| `results/` | Harness results per run; index experiment table |
| `scripts/` | TAQ benchmark tooling: playground setup, reference builders, DuckDB q-semantics corrections, index experiment, helpers |
| `PROGRESS.md` | Chronological log with the evidence for every claim |
| `vendor/` | `NYSETAQBenchmarks` and `kx-skills` (KX, Apache 2.0) as read-only git submodules |

---

## Limits and open items

- **No q output in the results.** No reference in this repository came from
  kdb+, KDB-X or any other q process. TAQ references are KX's DuckDB
  queries corrected to q semantics; synthetic references are our Python
  reading of q, checked claim by claim against KX's q reference
  (code.kx.com). Before relying on a translation, validate it with the
  harness against output captured from your own kdb+ system; that is the
  only reference the plugin treats as ground truth.
- The capture step (`capture.py` over IPC, `kdbmig_capture.q` on the host)
  is written from KX's protocol and q documentation; its IPC decoder and
  encoder are checked against the byte examples on code.kx.com, and
  `capture.py` runs end to end against a stand-in kdb+ that answers as the
  documentation defines (`tests/capture`), and against q processes on
  PeachQ (`tests/peachq`), where the two scripts that run inside q,
  `kdbmig_capture.q` (the on-host path) and `kdbmig_listen.q` (discovery),
  run too. No test here runs kdb+ itself, so check the first capture
  against your system: the row counts in `inventory.json` against your
  own, and a few references by eye.
- HDB layouts: date-partitioned, splayed and in-memory tables are covered
  by the capture test, including an empty latest partition. A segmented
  HDB (`par.txt`, partitions over two directories) is captured over IPC
  and with the on-host script in the PeachQ suite, with the same rows per
  partition either way. Columns
  enumerated against other sym files arrive as symbols over IPC (KX's IPC
  page: enumerations are converted to values before sending), and the
  on-host script resolves them with `value`; untested with several sym
  files. Partitioning by month, year or int is read from `.Q.pf`; only
  date partitions are tested. kdb+ compresses IPC messages to non-local
  clients; the decompression follows the algorithm KX's documentation points to
  (javakdb) and is checked against messages javakdb compressed. TLS
  (`tcps://`) follows KX's TLS page and is tested against a local TLS
  server that speaks the kdb+ handshake, not against kdb+ itself; Unix
  domain sockets are not supported. Queries that use q variables need them
  defined in the process the references are captured from (usually the
  gateway).
- Formats: Parquet and q CSV. Reading kdb+'s own splayed or partitioned
  binary files directly is not supported.
- Types without a rule load as VARCHAR with a note to review (mixed lists,
  nested lists beyond numeric ones, enumerations other than sym).
- Applications are not changed by the plugin. It lists the ones that talk
  to kdb+ (from a day's listener log and from you) and drafts what each
  becomes; their owners make the change. Clients quiet during the listening
  window do not appear in the log. Only the Python replacement code is
  tested here; other languages follow QuestDB's own client documentation.
  A subscriber becomes polling: rows later than its lookback window are
  missed, so the window must cover the feed's worst delay.
- The bridge follows the subscription protocol KX documents for `u.q` and
  `tick.q` and is tested against a stand-in written from that
  documentation and against a tickerplant on PeachQ; a tickerplant customised away from it (another `upd`
  signature, no `time` column first, a different end of day) needs the
  bridge adapted. It does not replay the tickerplant log: it catches up
  from an RDB, or a missed day is refilled from the HDB, by day for tables
  partitioned by day, by whole partition otherwise. The catch-up matches
  rows by their designated timestamp, which assumes two tickerplant
  messages of one table never carry the same time.
- Permissions: `verify` proves that QuestDB does what `permissions.json`
  says; that the spec matches what the kdb+ handlers did rests on the
  review with you, since checking it in kdb+ would mean logging in as each
  user. Rules with no QuestDB equivalent are listed, not enforced. A row
  filter column must be SYMBOL. QuestDB checks a table read in an
  `IN (SELECT ...)` subquery inside a view against the caller's own
  permissions (a JOIN is not checked that way), so the filter reads the
  entitlements through `rls_my_entitlements`, which every filtered
  principal is granted and which returns only the caller's rows.
- q functions become Python ports only when their source is provided; the
  two tested here are a stateful scan and an end of day write. Event-driven
  q (`.u.upd` handlers, timers, complex event processing in the RDB) and q
  that calls other processes are reported for a person, not translated.
- TLS was tested against open source QuestDB behind a TLS proxy: self-signed
  with `tls_verify=unsafe_off`, a private CA with `tls_roots`, and the
  refusal when neither is set, for both REST and QWP. Token delivery was
  checked (Bearer header on REST and on the QWP upgrade, forwarded to a
  remote runner on stdin), and a token connects to QuestDB Enterprise over
  `wss` with a self-signed certificate (`tls_verify=unsafe_off`); run
  `kdbmig run qsql "SELECT 1"` against the customer's instance first. With
  QWP (Rust TLS), `tls_roots` must hold the CA that signed the server
  certificate; a self-signed certificate used as its own CA is
  rejected (`CaUsedAsEndEntity`), so demo boxes with one use
  `tls_verify=unsafe_off`.
- Dashboards: on the 10.3 and later console, gauges, bullets, treemaps,
  sankeys, sunbursts, graphs, point maps, radars, tree views and KPI texts
  convert to panels or custom charts, and selections and click actions to click to
  filter (one binding per cell). Some of those mappings are inferences the
  report flags: KX documents no flow ends for Sankey and no ring columns for
  Sunburst, so they come from the data source's column order; a Graph's
  node labels and selections are dropped; a tree view needs one column per
  level from the translation (QuestDB has no recursive queries, so the depth
  must be known), shows a `(null)` leaf where a branch is shorter, and
  drops its selection. Still no equivalent for 3D
  charts, the Trade widget, write-back forms, buttons and
  navigation, `nav` and `url` actions, range selections (a drag on a chart
  zooms it without setting a variable), notifications, popups, themes and
  JavaScript formatters; streaming becomes 1 second polling. On a 10.2
  console the panel components fall back to tables, and its import file
  leaves out highlight rules (the apply payloads carry them).
- Performance: QuestDB timings exist only QuestDB against QuestDB (index
  variants). No kdb+ performance comparison has been made or will be
  published from this work.

---

## Licensing and credits

Apache License 2.0 (`LICENSE`); attributions in `NOTICE`.

This project uses three KX repositories under Apache 2.0:

- **[NYSETAQBenchmarks](https://github.com/KxSystems/NYSETAQBenchmarks)**,
  a git submodule: queries, parameters, data pipeline and DuckDB runner
  used for the TAQ tests and the scale check. Our translations of its q
  queries and our corrections of its DuckDB queries are derived works.
- **[kx-skills](https://github.com/KxSystems/kx-skills)**, a git
  submodule: KX Dashboards semantics, rewritten as the dashboard mapping.
- **[javakdb](https://github.com/KxSystems/javakdb)**: the reference KX's
  documentation names for IPC compression. Our Python decompressor is an
  independent implementation, tested against messages javakdb serialized
  (used as a library, not copied).

The kdb+ IPC client and the capture script are written from KX's public
documentation at [code.kx.com](https://code.kx.com). `NOTICE` lists exactly
what derives from each. No KX code, binary or documentation is included.
kdb+, q and KX are trademarks of KX Systems, Inc.; this project is not
affiliated with or endorsed by KX.

No result, reference or test in this repository was produced with a KX
binary, and running the tests needs none: every translation reference comes
from DuckDB queries checked against q semantics or from Python. The q
process suite runs on [PeachQ](https://github.com/peachq-org/peachq) (MIT),
which CI downloads from its release page; no PeachQ code is included here.
