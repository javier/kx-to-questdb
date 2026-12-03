---
name: discover
description: Find out which q queries a kdb+ system actually runs and which clients connect to it (feed handlers, subscribers, query clients), by logging the messages a replica or approved process receives for a day, then turning the log into queries.jsonl candidates and a client inventory. Optional; run before translating when nobody has a complete list of the q in use.
argument-hint: "[path of listener logs, if already collected]"
---

# Discover the workload

Use this when the customer cannot list the q their users and applications
send. It produces `workload/candidates.jsonl` (every distinct query shape,
with how often it ran and by whom), `workload/clients.json` and
`workload/WORKLOAD.md`. Clients feed the clients skill.

## Agree where and how long, before anything runs

`kdbmig_listen.q` replaces the process's message handlers (`.z.pg`, `.z.ps`,
`.z.po`, `.z.pc`) with wrappers that log each message, until
`.kdbmig.stop[]` puts the originals back. That is a change to a running
kdb+ process, so tell the user, and have the process owner agree to:

- **Where**: a replica, a test or secondary gateway, a chained tickerplant
  (for feed and subscriber traffic). Not a process on the critical path.
- **How long**: one full business day covers most queries; month end or
  other periodic jobs need their day too.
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

```
kdbmig run capture script --kind listen --out kdbmig_listen.q
```

Give the user these lines for the approved process (a q session on it, or
their deployment tooling):

```
q)\l kdbmig_listen.q
q).kdbmig.listen "/path/to/kdbmig_listen.log"
```

and, at the end of the agreed window:

```
q).kdbmig.stop[]
```

`stop` restores the handlers that were there before (or the defaults, with
`\x`). Read the script's header before handing it over; it lists every q
construct used, from code.kx.com.

## Report

Copy the log(s) to the migration directory, then:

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
