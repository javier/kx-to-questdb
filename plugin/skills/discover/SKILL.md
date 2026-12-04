---
name: discover
description: Find out which q queries a kdb+ system actually runs and which clients connect to it (feed handlers, subscribers, query clients), by logging the messages a replica or approved process receives for a day, then turning the log into queries.jsonl candidates and a client inventory. Optional; run before translating when nobody has a complete list of the q in use.
argument-hint: "[path of listener logs, if already collected]"
---

# Discover the workload

Questions to the user: only those in `../migrate/QUESTIONS.md`, each
started with its ID and wording there ("C4. Where does the list of
q queries come from?"), and only when you cannot work out the answer.

Use this when the customer cannot list the q their users and applications
send. It produces `workload/candidates.jsonl` (every distinct query shape,
with how often it ran and by whom), `workload/clients.json` and
`workload/WORKLOAD.md`. Clients feed the clients skill.

## Where and how long, agreed before anything runs

`kdbmig_listen.q` replaces the process's message handlers (`.z.pg`, `.z.ps`,
`.z.po`, `.z.pc`) with wrappers that log each message, until
`.kdbmig.stop[]` puts the originals back. That is a change to a running
kdb+ process, so the owner must agree to running it at all (C4's "log the
traffic" answer is that agreement). Where and how long are C5: when the
facts settle them (one process the clients query; traffic every few
seconds, so a short window sees every caller), state your choice with
those facts and go on; ask C5 when they do not. Either way the user knows,
before it starts:

- **Where**: a replica, a test or secondary gateway, the HDB or RDB the
  query clients use. Not a process on the critical path. Not a primary
  tickerplant: it receives every feed message, and logging each one adds
  work to the most latency-sensitive process there is. To learn a
  tickerplant's subscribers, query `.u.w` once over IPC instead (its
  documented subscription table); publishers show up as the handles that
  connect to it (`.z.po`), which the owner can name.
- **How long**: one full business day covers most queries. It misses jobs
  that run weekly, at month end or quarter end, which are often the most
  unusual q: ask the owner what runs on a schedule, and capture those
  separately.
- **What is written**: every query's text and the user and IP address of
  every client, to a file on the kdb+ host. Function arguments over a size
  limit and all published data are summarised as `<type count>`, never
  written. The log can still contain identifiers (accounts, symbols in
  queries): treat it like the data.
- **Cost**: a little work per message (timing, one line of JSON).

Record the agreement: `kdbmig journal add --step discover --actor user
--subject migration:listener --action "listener approved" --note "<where, how
long, who approved>"`.

## Run it

The plugin does it over IPC, with the kdb+ login it already uses
(`KDB_USER`/`KDB_PASSWORD`); never ask the user to type q:

```
kdbmig run capture listen start --kdb host:port --log /path/on/kdb/host/kdbmig_listen.log --seconds 86400
kdbmig run capture listen status --kdb host:port
kdbmig run capture listen stop --kdb host:port
kdbmig run capture listen fetch --kdb host:port --log /path/on/kdb/host/kdbmig_listen.log --out kdbmig_listen.log
```

- `start` writes `kdbmig_listen.q` on the kdb+ host next to the log,
  through the connection, loads it and starts it. With `--seconds` the
  listener stops itself at the first message after the deadline: the
  safety does not depend on this session staying open. Always give one.
- `stop` (at the end of the window, or to check after the deadline) puts
  back exactly what was there: handlers the process had get their
  originals, the ones it did not have are deleted (q's defaults apply, as
  before). It then checks each handler and fails if one is not as it was.
  When they all are, it deletes the `.kdbmig` functions (only the empty
  context name stays: q cannot delete a namespace itself). Run it also
  after a deadline stop: that leaves the functions loaded. Running it again
  is harmless. The script and the log stay on the kdb+ host; tell the
  owner where, once the log is fetched.
- `fetch` copies the log here over the same connection.
- The log path is on the kdb+ host. On a process started with `-u` (file
  access limited to its working directory), use a path inside it.

Only when the agent cannot connect to the process (no network path, path C
of the capture skill), write the script with
`kdbmig run capture script --kind listen --out kdbmig_listen.q` for the
owner to load; its header says how. Read the header before handing it
over; it lists every q construct used, from code.kx.com.

## Report

```
kdbmig run workload report --logs kdbmig_listen.log --out workload
```

Walk the user through `WORKLOAD.md`:

- **Clients**: user, address, role (publisher, subscriber, query client,
  other async), message counts, top calls. Roles come from what each client
  sends; ask the owner to confirm them. Hand the list to the clients skill.
- **Query shapes**: literals (dates, symbols, numbers, strings) are
  templated, so one shape stands for every parameter value seen. Most
  frequent first, with errors and timings. Publishes and subscriptions are
  listed for the clients, not as queries.

**Functions nobody called in the window.** Before asking about them (C8),
look for other callers: the data sources of every dashboard export (KX
Dashboards call functions directly, not through the logged clients),
scheduled jobs the owner named (`.z.ts`, cron, end of day), and other
functions that call them (`attach` gives their source). A function with a
caller is in use: say who calls it and migrate it without asking. Ask C8
only for the ones left, with what you checked.

Choose the queries to migrate with the user (frequent ones, the ones behind
dashboards and reports, anything with errors to understand), then:

```
kdbmig run workload select --candidates workload/candidates.jsonl --ids a,b,c --out queries.jsonl
kdbmig run workload select --candidates workload/candidates.jsonl --min-count 10 --out queries.jsonl
```

Then continue with capture (`attach` adds function source, `reference`
captures kdb+ results) and translate. A shape's example is the latest run
of it without an error; its `params` show the other values seen, which are
the ones worth testing.
