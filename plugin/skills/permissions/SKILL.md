---
name: permissions
description: Map kdb+ access control (the -u/-U user file, .z.pw/.z.pg/.z.ps checks, entitlement tables that filter rows per user) to QuestDB Enterprise users, groups, service accounts, grants and row-level security views, then apply and verify it. Use when the kdb+ system restricts who sees what and the target is QuestDB Enterprise.
argument-hint: "[permissions.json]"
---

# Map access control

Questions to the user: only those in `../migrate/QUESTIONS.md`, each
started with its ID and wording there ("C4. Where does the list of
q queries come from?"), and only when you cannot work out the answer.

kdb+ has no built-in roles: access control is a user file and q code in
the message handlers, often reading an entitlement table. QuestDB Enterprise
has users, groups, service accounts, grants down to columns, and row-level
security through views. This step reads the first, writes a spec for the
second with the user, and applies and verifies it with a script.

## 1. Capture

```
kdbmig run capture permissions --kdb host:port --out .
kdbmig run capture export --kdb host:port --out <copy_root>/export --tables .perm.allowed
```

`permissions/found.json` lists the user names of the `-u`/`-U` file (read
on the kdb+ side: passwords never leave it), and `permissions/handlers/`
holds the source of every custom `.z` handler (`.z.pw`, `.z.pg`, `.z.ps`,
HTTP and websocket handlers); kdb+'s own definitions are listed as
built-ins. Under `-u`, kdb+ refuses remote reads of files outside its
directory: then the on-host script (`kdbmig_capture.q`) writes the same
`permissions/` locally. Export the entitlement tables the handlers read by
name with `--tables` (namespaced ones too: `.perm.allowed` becomes
`perm_allowed`).

## 2. Write the spec, with the user

Read the handlers and the entitlement data, then write `permissions.json`
(format in `plugin/scripts/permissions.py`):

- `users`, `service_accounts` (applications), `groups` with their members.
- `endpoints`: `HTTP` for anything using the Web Console, REST or QWP;
  `PGWIRE` for BI tools. Without one, a principal cannot connect at all.
- `grants`: `SELECT` on tables or columns (`"trade(sym, price)"`), for
  checks that allow or deny whole tables or columns.
- `rows`: for checks that filter rows by user (the usual
  `where sym in allowed[.z.u]` in `.z.pg`): the tables and their SYMBOL
  filter column, who reads through the filter (`to`), and where the
  entitlements are (the exported table, its principal and value columns,
  optionally a table-name column). Entitlements may name groups.
- `unmapped`: every rule with no QuestDB equivalent, with the reason:
  time-of-day limits, query rewriting, throttling, logging, calls to an
  external entitlement service, and rules on which functions a role may
  call (QuestDB grants work on tables, views and columns: a user who can
  read a table can run any SELECT on it). Say what the nearest mapping is
  and what it leaves open (for example: traders lose `riskEod`, but can
  still compute breaches from the rows they may read). These go to the
  report for a person.
- A kdb+ "admin" whose handler lets them run anything maps to what they
  actually did, not to `DATABASE ADMIN`: in kdb+ that is a query
  privilege, while QuestDB's database admin also creates and drops tables
  and manages users. Read the workload log: if they only ran selects,
  grant `SELECT` on every table (and the views); add write grants only for
  writes the log shows. Propose `DATABASE ADMIN` only for the people who
  will administer QuestDB, and say why.
- Names that collide with QuestDB Enterprise's built-in administrator
  (`acl.admin.user`, `admin` by default; ask the QuestDB administrator if
  it was changed): `CREATE USER IF NOT EXISTS admin` does nothing, and the
  grants would land on the superuser. Propose a new name (`kdb_admin`) for
  the kdb+ user (question F6), and update the client plans to match.
- Async messages: a `.z.pg` check applies to synchronous calls only. If the
  process leaves `.z.ps` at its default, any user can run any q
  asynchronously. Report that as a finding about the current estate; it is
  not reproduced in QuestDB, which checks every statement.

Review it with the user line by line, and journal it:
`kdbmig journal add --step permissions --actor user --subject permission:mapping
--action "mapping approved" --input-file permissions.json`.

What changes for the users, and must be said:

- Passwords are not migrated (kdb+ keeps them in its own file, often
  hashed). Users are created without one; the administrator sets passwords
  or external authentication (OIDC; a group can map an external one with
  `CREATE GROUP ... WITH EXTERNAL ALIAS`).
- Filtered tables are read as `rls_<table>`: translated queries, dashboards
  and client code of users under a filter must use that name.
- `rls_entitlements` is the copy of the kdb+ entitlements: run
  `permissions entitlements` whenever the source changes (a scheduled job
  in place of whatever updated the kdb+ table).

## 3. Apply and verify

The principal running this needs `DATABASE ADMIN WITH GRANT OPTION`, or the
individual permissions with the grant option (README, "QuestDB Enterprise
permissions").

```
kdbmig run permissions plan --spec permissions.json --out permissions.sql   # review it
kdbmig run permissions apply --spec permissions.json                        # --replace on reruns
kdbmig run permissions entitlements --spec permissions.json
kdbmig run permissions verify --spec permissions.json
```

`apply` refuses if `rls_entitlements`, `rls_my_entitlements` or an
`rls_<table>` name is taken, and if a filter column is not SYMBOL.
`verify` checks every grant against `SHOW PERMISSIONS`, flags a principal
that can read a filtered table directly, and checks each entitled user's
rows by logging in as a temporary service account with that user's
entitlements: it must see exactly the allowed rows and not the base table.
It proves the QuestDB side does what the spec says; that the spec matches
what the kdb+ handlers did is the review in step 2, which is why it is the
user's decision in the journal.
