---
name: capture
description: Collect what a kdb+ to QuestDB migration needs from the customer's kdb+ (tables and their meta, data, q function source, reference outputs of the queries), by connecting to kdb+ over IPC or by giving the user one q command to run on the kdb+ host. First step of a migration, before assess.
argument-hint: "[host:port of kdb+, or 'offline']"
---

# Capture from kdb+

Questions to the user: only those in `../migrate/QUESTIONS.md`, each
started with its ID and wording there ("C4. Where does the list of
q queries come from?"), and only when you cannot work out the answer.

The goal: the user never writes q. This step produces, in the migration
directory:

```
inventory.json        tables, partitions, row counts, q functions
meta/<table>.csv      meta of every table (q types and attributes)
functions/<name>.q    source of every q function
export/...            the data, in the layout assess reads
reference/<id>.csv    kdb+ output of each query in queries.jsonl
```

## Connect first, ask with numbers

Do the cheap work before asking the user anything, so every question comes
with the facts that decide it:

1. **Which process.** Ask for the kdb+ process that holds the history and
   the functions: the HDB, or a gateway that sees it. Say what the other
   processes are for, so it is clear nothing is being left out: the
   tickerplant and RDB come in later, at the replay step, when the bridge
   subscribes to the tickerplant and catches up from the RDB. Write their
   addresses in STATUS.md for then.
2. **Credentials** (below), then connect with a plain address. Do not ask
   about TLS first: if kdb+ is TLS-only, the login gets no reply and the
   error says to try `tcps://`; only then ask for the TLS settings (below).
3. **Discover** (meta, row counts, functions; cheap, no data moved), then
   choose the path with the user, giving: the total rows and the largest
   tables, where kdb+ runs relative to this machine (the same host, the
   same network, across a WAN), and an estimate. The client side of an
   export handles about 1M rows a second per worker (decode, convert,
   write Parquet; measured on a laptop, one worker); the network adds rows times row
   width (8 bytes per numeric or temporal column, about 4 per symbol, the
   average length for strings) divided by the link speed. When kdb+ is on
   this machine or the estimate is under about 10 minutes, do not ask:
   say "path A, about N minutes" and go on.

## Choose the path with the user

When it is not obvious, ask which of these fits, with the numbers above;
recommend the first that applies.

| Path | When | What runs where |
|---|---|---|
| A. IPC | the plugin's machine can reach a kdb+ process (an HDB, or a gateway that has the tables and functions), and the network can carry the data | everything with `capture.py`: resumable, partitions in parallel with `--workers` |
| B. IPC + on-host export | kdb+ reachable, but the HDB is large | discover, functions and references over IPC; the data exported on the kdb+ host by `kdbmig_capture.q` (one command) |
| C. On-host only | no network path from here to kdb+ | one command on the kdb+ host runs `kdbmig_capture.q`; the user copies its output directory here |
| D. Existing export | the customer already exports Parquet (PyKX, arrowkdb, their own job) | discover over IPC (or `kdbmig_capture.q -noexport`) for meta and functions; use their Parquet as `export/` |

Credentials for IPC: ask the user to set `KDB_USER` and `KDB_PASSWORD` in
the shell that runs Claude. Never put them on a command line or in a file
(`capture` refuses an address with credentials in it).

A variable set after Claude started does not reach this session (a `!`
command runs in a shell of its own). Whenever you need one that is not set
(`KDB_PASSWORD_<USER>`, `QDB_TOKEN`, ...), give the user the steps, with
the exact names:

1. Type `/exit`; the work so far is saved in this folder.
2. In the same terminal: `export KDB_PASSWORD_ALICE=...` (one line each).
3. `claude --continue` resumes this conversation with the variables set.

TLS, only when a plain login fails with the "try tcps://" hint (or the
user says kdb+ runs with `-E 1` and wants TLS used): use
`--kdb tcps://host:port`, and the user sets what a q client would
(code.kx.com/q/kb/ssl): nothing for a public CA; `KX_SSL_CA_CERT_FILE` for
a private CA; `SSL_VERIFY_SERVER=HOSTIP` to also check the host name;
`KX_SSL_CERT_FILE` and `KX_SSL_KEY_FILE` if kdb+ requires a client
certificate; `SSL_VERIFY_SERVER=NO` only for a self-signed demo server, and
say that it turns certificate checks off. If the user already connects
with a q client over TLS, the same environment works. A login that gets no
reply in 30 seconds on a plain address usually means a TLS-only server.
Use a replica or a quiet period when the user can: `reference` runs every
query, and `export` reads every table.

## Path A and B: over IPC

```
kdbmig run capture discover  --kdb host:port --out .
kdbmig run capture attach    --functions functions --queries queries.jsonl
kdbmig run capture reference --kdb host:port --queries queries.jsonl --out reference
kdbmig run capture export    --kdb host:port --out <copy_root>/export   # path A only
```

- `discover` lists tables (with `tables[]`), their `meta`, partitions and
  row counts, and every q function in the root and in user namespaces
  (single-letter namespaces are KX's own and skipped). Show the user the
  table list and row counts.
- Build `queries.jsonl` with the user (see the translate skill): the q they
  run, from gateway code, dashboards, scripts. `attach` then adds to each
  query the source of the functions it calls, following calls between
  functions, so the translator can port them.
- `reference` runs each query on kdb+ and saves the result as a table. A
  dictionary result is made one deterministically (keyed tables unkeyed;
  the pivot idiom's dictionary of dictionaries joined row by row; a column
  dictionary flipped; any other dictionary as `key` and `value` columns),
  and the shape is recorded as `"result"` in queries.jsonl for the
  translator. Never wrap a query by hand to make its result a table.
- A query whose q writes (an end of day job) changes the process it runs
  on. Offer the user the choice, before running anything:
  - run it on a copy: a scratch q process that loads the same HDB
    (`q /path/to/hdb -p <port>` on its host), so the write lands in that
    process's memory, and `reference --kdb copyhost:port --ids <id>`; this
    also validates the write itself. Best when the HDB loads quickly;
  - or no reference run: when the job has already written its output for a
    past date, that output (exported with the table) is the reference;
  - or translate only, with the write validated later.
  Never run it on the live HDB.
- A query whose q mixes history with today's data (a function that opens a
  handle to the tickerplant or RDB, or reads `.z.d`/`.z.D`): propose the
  split yourself. Capture the reference for the history part only (the
  dates up to the last HDB partition), and note the live part for the
  shadow comparison during the parallel run (validate skill). A reference
  of the whole result would not match later by construction.
- Entitlement-filtered queries (the q filters by `.z.u`): the reference as
  the capture user shows what that user sees. When the user can provide
  the logins of a few entitled users (password in `KDB_PASSWORD_<USER>`,
  never on a command line), also capture theirs:
  `reference --as-user alice --ids <ids> --out reference_alice`. After the
  permissions step these are the ground truth for each user's row filters.
  A query written as a call to a named function (`.api.trades[d;`AAPL]`)
  goes as the list a client sends, `(`.api.trades;d;`AAPL)`, because
  entitlement handlers often refuse text and lambdas from non-admin users;
  the capture login evaluates the arguments and shapes the result. Other
  queries go as text. When kdb+ refuses the user's call, the refusal is
  their reference (`<id>.refused`, the message): QuestDB must refuse it
  too. Wrappers you wrote (a history split) are refused for such users by
  design: capture the history part for them only if their own function
  can be called with a past date range.
- `export` pages through each table (`--chunk` rows per request) and writes
  Parquet in the plugin's layout, one directory per table and partition.
  It resumes: after an interruption, run the same command again and it
  fetches only the pages not on disk (a part whose row count changed in
  kdb+ starts over; `--restart` redoes everything). `--workers N` exports
  partitions over N connections; agree N with the kdb+ owner, since each
  connection is a query running on their process, and prefer a replica.

For QuestDB Enterprise targets with access control to carry over, also run
`capture permissions` (user names and custom `.z` handlers) and export the
entitlement tables the handlers read: see the permissions skill.

## Path B, C and D: on the kdb+ host

Write the script and hand the user exactly one command:

```
kdbmig run capture script --out kdbmig_capture.q
```

Tell the user to copy `kdbmig_capture.q` to the kdb+ host and run, for an
HDB directory:

```
q kdbmig_capture.q -db /path/to/hdb -out /path/to/capture -queries queries.jsonl
```

or, inside a running process whose functions the queries call (a gateway):

```
q)\l kdbmig_capture.q
q).kdbmig.run `out`queries!("/path/to/capture";"queries.jsonl")
```

`-noexport` skips the data (path B and D). If the run stops, the same
command again keeps the parts already written (each part's `.done` marker
is written after its CSV). For a large HDB, several q processes can share
the export: give each `-tables` with its own tables. The script only reads. It writes
q CSV (`\P 0`, full precision); CSV with quotes or line breaks inside
values is fragile for any reader, so for tables with free text prefer path A
or a Parquet export.
Ask the user to copy the output directory to the migration host (under
QuestDB's copy root for `export/`), then continue with assess.

## Check the capture

Compare `inventory.json` with what the user knows: tables, row counts per
partition, functions. Tell them which layouts were seen: date-partitioned,
splayed, in-memory, and anything not yet tested here (a segmented HDB with
`par.txt`, several sym files, month or int partitions): the plugin follows
KX's documentation for those but has not been run on one, so check those
tables' counts and a few references by eye. Empty partitions are exported
as empty files with the table's schema; `meta` cannot type list columns
when the latest partition is empty, and assess then reads the types from
the data.

## Then

`/kdb-to-questdb:assess` with `--source <copy_root>/export --meta meta`.
Record the chosen path in STATUS.md.
