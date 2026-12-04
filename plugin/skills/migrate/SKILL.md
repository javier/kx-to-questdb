---
name: migrate
description: Plan and run a kdb+ to QuestDB migration end to end (assess the export, load and verify the data, translate q queries, validate them against kdb+ output, replace the tickerplant, convert KX Dashboards). Use when someone wants to migrate a kdb+ system, or asks where a migration stands.
argument-hint: "[migration dir]"
---

# kdb+ to QuestDB migration

A migration lives in one directory (default `./kdb-migration`, or
`$ARGUMENTS`). Every step reads and writes files there, so work can stop and
resume. Keep `STATUS.md` in it up to date: one line per step with its state
and the evidence (counts, file names).

```
kdbmig.json        where scripts run and where QuestDB is (see below)
inventory.json     capture output: tables, partitions, row counts, functions
meta/<table>.csv   meta of every table (capture writes it)
functions/<name>.q q function source (capture writes it)
manifest.json      assess output: tables, files, column plans
overrides.json     human decisions that change the plan (kept across runs)
assessment.md      schema report: read by people and by the translator
queries.jsonl      q query inventory {"id","q","ordered","description","functions"}
params.json        values for q variables the queries use
reference/<id>.csv kdb+ output for each query (capture writes it)
translations/<id>.sql or <id>.py
runs/<n>/          harness results per validation round
REPORT.md          final validation report
journal.jsonl      everything the migration did, one record per action
MIGRATION_LOG.md   the journal for people (`kdbmig journal render`)
workload/          discover output: query candidates, clients, WORKLOAD.md
clients/<name>.md  replacement plan per client application
permissions/       capture output: kdb+ user names, custom .z handler source
permissions.json   access control mapping, reviewed with the user
permissions.sql    what permissions.py applies
schema.sql         the final QuestDB schema (export_schema)
```

## The journal

`journal.jsonl` is the audit trail: for every table, query, function,
dashboard, view and permission, what went in (the q, the meta, the
rule), what came out (the SQL, the DDL, the port), who decided (script,
agent or user), why, and the validation result. Scripts run through
`kdbmig run` record their own actions. Record yours and the user's:

```
kdbmig journal add --step translate --actor agent --subject query:q42 \
  --input-file translations/q42.q --output-file translations/q42.sql \
  --note "q's table order is sym-major here: added ORDER BY sym, ts"
kdbmig journal add --step assess --actor user --subject table:orders \
  --action "orderId stays VARCHAR" --note "ids are unique per row"
```

Add a record whenever the result is more than a direct translation (an
ORDER BY added for q's table order, a Python port, a skip, a type or
partitioning choice, a table mapped to a view, anything the user decided)
and whenever the user makes a decision. Subjects are `table:`, `query:`,
`function:`, `dashboard:`, `view:`, `permission:` followed by the name.
Run `kdbmig journal render` at the end of every step and point the user
to MIGRATION_LOG.md.

## kdbmig.json

```json
{"host": "localhost:9000",
 "copy_root": "/data/import",
 "remote": {"ssh": ["ssh", "-i", "~/.ssh/key.pem", "ubuntu@10.0.0.5"], "dir": "/data/work/kdbmig"}}
```

- `host`: QuestDB as seen from where scripts run: `host:port`, or a QWP
  connect string for TLS (`wss::addr=db:9000;`, `tls_roots=ca.pem;` for a
  private CA, `tls_verify=unsafe_off;` only for a self-signed demo box, after
  asking the user). Never put a token or password in kdbmig.json: ask the
  user to export `QDB_TOKEN` (Enterprise) or `QDB_USERNAME`/`QDB_PASSWORD`
  in the shell that runs Claude; `kdbmig` forwards them to a remote runner on
  stdin. `kdbmig info` shows the settings with secrets masked.
- `copy_root`: the directory QuestDB serves as `cairo.sql.copy.root`
  (`read_parquet` paths are relative to it). The export must be inside it.
- `remote`: omit when Claude runs on the machine that has the export and
  reaches QuestDB. With it, `kdbmig run` syncs the scripts and runs them
  over SSH; paths given to scripts are paths on that machine. Use
  `kdbmig push` and `kdbmig fetch` to move small files (queries,
  translations, results) between here and there.

Scripts run with `kdbmig run <script> [args]` from the migration directory
(`kdbmig` is on PATH while the plugin is enabled; it is
`${CLAUDE_PLUGIN_ROOT}/bin/kdbmig`).

## Steps

0. `/kdb-to-questdb:discover` (optional): when nobody has the list of q in
   use, log what a replica or approved process receives for a day; it gives
   the query candidates and the client inventory. Needs the process
   owner's agreement.
   `/kdb-to-questdb:capture`: get tables, meta, data, q functions and
   reference outputs from kdb+, over IPC or with one command on the kdb+
   host. The user chooses the path; nobody writes q.
1. `/kdb-to-questdb:assess`: plan the schema from the export and `meta`.
   Needs decisions from a person: review assessment.md with them.
2. `/kdb-to-questdb:load`: restage, load, verify every column.
3. `/kdb-to-questdb:translate`: q to SQL with the q-translator agent.
4. `/kdb-to-questdb:validate`: harness against kdb+ output; fix rounds;
   report.
5. `/kdb-to-questdb:replay`: feed handlers over QWP instead of the
   tickerplant, checked against history.
6. `/kdb-to-questdb:dashboards`: KX Dashboards to Web Console notebooks.
7. `/kdb-to-questdb:clients`: what each feed handler, subscriber and query
   client becomes, with the code drafted for its owner.
   `/kdb-to-questdb:permissions` (QuestDB Enterprise): users, groups,
   grants and row filters from the kdb+ user file, handlers and entitlement
   tables; applied and verified by a script.
8. Finish:
   - `kdbmig run cleanup --translations translations` lists the migration's scratch objects (everything
     named `kdbmig_`: replay's live tables and views, validation copies).
     Show the list to the user and drop them with `--drop` only on their
     yes. Anything the plugin creates for checking must be named `kdbmig_`,
     so this list is complete. It also lists write-back ports whose
     `TABLE` is still a `kdbmig_` name from validation (and exits 1): set
     each to the real table before handover.
   - `kdbmig run export_schema --out schema.sql` writes the final QuestDB
     schema (`SHOW CREATE DATABASE INCLUDE ALL`: tables, views,
     materialized views and, on Enterprise, users, groups and grants) as
     replayable SQL, without the scratch objects, with every column name
     quoted (QuestDB prints SQL keywords bare and then rejects them), and
     with every CREATE TABLE replayed under a scratch name to prove it. A
     statement that does not replay is marked in the file and fails the
     command: report it, never fix schema.sql by hand.
   - Bring REPORT.md up to date: it was written at validation, and later
     steps (replay, the parallel run, clients, permissions) add findings.
     Add a section per later step with its result and open items, from the
     journal, then `kdbmig journal render`.
   - REPORT.md ends with what the migration left on disk, for the owner to
     delete or keep on purpose: the export and staging directories under
     the copy root (a full copy of the data), refill exports, per-user
     references (each user's rows), the listener's script and log on the
     kdb+ host (`capture listen stop` printed where). Paths and sizes.
   - Hand over schema.sql, MIGRATION_LOG.md and REPORT.md. schema.sql holds
     no data or passwords, but on Enterprise it shows who can read what:
     share it accordingly.

## Ground rules

- The model never moves or transforms data. Every load, conversion and
  comparison is a script; if a script is wrong, fix the script and rerun it.
- Ask only what you cannot find out. Connect, discover and measure first;
  put each question with the facts that decide it (row counts, where kdb+
  runs, an estimate) and your recommended answer; when the answer is
  obvious, state it and go on. `QUESTIONS.md` (next to this skill) lists
  the questions a user prepares for, from the README: keep to them, and
  start each one with its ID and that wording ("C4. Where does the list of
  q queries come from?"), so the user can look it up.
- End every step's report with the next step and a question to go ahead
  ("Next is clients: shall I start?"), or with what you are waiting for.
  A list of steps left is not enough: the user should never have to ask
  what is next.
- Never ask the user to type q or run a command the plugin can run itself
  over its connections (the listener, a reference, a check).
- Never read the plugin's script sources to learn how a step works: the
  skills describe it. If a skill leaves something out, say so in the
  journal, so it can be fixed.
- A translation is done when the harness passes it against real kdb+
  output. If the reference came from somewhere else (another engine, a
  hand-written expectation), say so in the report: it must be checked
  against q semantics first.
- No KX binaries are needed on the QuestDB side. Everything from kdb+ comes
  through the capture step: over IPC to the customer's running kdb+, or from
  `kdbmig_capture.q` run on their host.
- Read the `kdb-to-questdb` skill for type and query mapping.
