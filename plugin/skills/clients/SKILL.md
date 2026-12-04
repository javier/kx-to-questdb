---
name: clients
description: Plan how each application that talks to kdb+ moves to QuestDB (feed handlers that call .u.upd, tickerplant subscribers, query clients, gateways, dashboards), from the client inventory the discover skill builds or from the user's own list, and write the replacement code with QuestDB's QWP clients. Use after discover, or whenever the user asks what happens to their kdb+ applications.
argument-hint: "[workload/clients.json]"
---

# Move the clients

Questions to the user: only those in `../migrate/QUESTIONS.md`, each
started with its ID and wording there ("C4. Where does the list of
q queries come from?"), and only when you cannot work out the answer.

The data, queries and dashboards move with the other steps; the programs
that connect to kdb+ have to be changed by their owners. This step lists
them, says what each becomes, and drafts the code.

## Inventory

Start from `workload/clients.json` (discover skill) and add what the user
knows: applications that were quiet during the listening window, their
language and the kdb+ library they use (javakdb, the C API, a C# or Python
library, q itself). For each one record:

```
kdbmig journal add --step clients --actor agent --subject client:<name> \
  --action "replacement planned" --input "<role, language, what it calls>" \
  --output "<the replacement below>" --note "<anything that changes for its owner>"
```

and write `clients/<name>.md` with the plan and the code sketch.

## What each role becomes

| kdb+ client | In QuestDB | Notes for the owner |
|---|---|---|
| Feed handler: async `.u.upd[table; data]` to a tickerplant | A QWP sender in the same program: one row per tick, `at=` the event timestamp | Create the table first from the migrated schema (do not let the sender create it). Declare `DEDUP UPSERT KEYS` on the designated timestamp plus the tick's identity, so a resend after a reconnect does not duplicate rows. The WAL replaces the tickerplant log; on Enterprise, `sf_dir` buffers to disk through outages |
| Subscriber: `.u.sub` then an `upd` callback (RDB, CEP, client screens) | `kdbmig.subscribe.Subscriber`: polls the table over QWP and hands each new row over once | QuestDB has no push. Latency is the poll interval (500 ms by default). Choose a key that identifies a row and a lookback longer than the latest a row arrives; rows later than that are missed, so say what the feed's worst case is. State kept in the RDB (bars, last value per key) usually becomes a materialized view instead (replay skill) |
| Query client: sync q queries | The validated SQL from `translations/`, over a QWP query with bind parameters | Parameters bind as `$1`, `$2`; never format values into the SQL text. A parameter that cannot bind (a `SAMPLE BY` stride, an identifier) is checked against a fixed set before it goes into the text |
| Query client of an entitled user (the q filters by `.z.u`) | The same SQL reading the row-level views (`rls_<table>`, permissions skill) instead of the tables | Fail closed: until the permissions step has created the views, the client errors ("table does not exist") rather than returning every row. Never write it against the base tables "until permissions is done" |
| BI tool or `psql` | PGWire on port 8812 (Enterprise grants `PGWIRE`) | QWP for applications; PGWire only where a tool needs it |
| KX Dashboards | Web Console notebooks (dashboards skill) | |
| Gateway that routes RDB and HDB queries | Usually nothing: one QuestDB table spans today and history | Its own logic (entitlements, joins across processes) moves as translations, ports or the permissions mapping |
| Other async calls | Review each: a write becomes a sender or SQL, a notification has no equivalent | |

## Entitled and full-access callers

When the kdb+ side filters by user (an entitlement table read through
`.z.u`), a shared query module must choose what each caller reads: entitled
users the `rls_` views, full-access accounts (services, admins with a grant
on the tables) the tables. Pass that choice in explicitly (a parameter or
the connecting user's role), never default to the base tables: a default to
the tables is an entitlement breach the day a trader's client uses it.
Put at the top of each entitled user's plan, before any code: "Do not
deploy before the permissions step has created this user's row filters."

Q clients that only read can also stay in q for a while: q's `.Q.hg` can
call QuestDB's REST endpoint (`/exec`, JSON) and `.j.k` parses the result.
Fine for small reads; mention it as a stopgap, with QWP in the client's
language as the target.

## Code

Python, as the plugin's scripts use it (`pip install questdb`; connect
strings and credentials as in the README's "Connecting to QuestDB"):

```python
import os
import questdb
from questdb import TimestampNanos

conf = os.environ.get("QDB_CLIENT_CONF", "ws::addr=localhost:9000;")

# feed handler: was neg[h](`.u.upd; `trade; data)
with questdb.connect(conf) as db, db.sender() as sender:
    for t in ticks:
        sender.row("trade", symbols={"sym": t.sym}, columns={"price": t.price, "size": t.size},
                   at=TimestampNanos(t.time_ns))

# query client: was h"select ... where sym=`IBM"
with questdb.connect(conf) as db:
    table = db.query("SELECT time, price FROM trade WHERE sym = $1", ["IBM"]).to_arrow()

# subscriber: was h(`.u.sub; `trade; `) and upd:{[t;x] ...}
from kdbmig.subscribe import Subscriber   # plugin/scripts/kdbmig/subscribe.py, copy it with the app
with questdb.connect(conf) as db:
    Subscriber(db, "trade", ts="time", key=["time", "sym", "seq"], lookback="5s").run(upd)
```

Other languages connect the same way (connect once, borrow a sender or a
query) with QuestDB's QWP clients; follow the client's own page, and the
`questdb` skill's client reference, for the exact API:

| Language (typical kdb+ library) | QuestDB client | Docs |
|---|---|---|
| Java (javakdb) | `org.questdb:questdb-client` | questdb.com/docs/connect/clients/java |
| C, C++ (the C API, `k.h`) | `c-questdb-client` | questdb.com/docs/connect/clients/c-and-cpp |
| C# / .NET | `net-questdb-client` | questdb.com/docs/connect/clients/dotnet |
| Go | `go-questdb-client` | questdb.com/docs/connect/clients/go |
| Rust | `questdb-rs` | questdb.com/docs/connect/clients/rust |
| Node.js | `@questdb/nodejs-client` | questdb.com/docs/connect/clients/nodejs |
| q itself (one kdb+ process feeding another) | Rewrite in one of the above; q has no QWP client | |

A subscriber in another language follows `kdbmig/subscribe.py`: query
`WHERE ts >= last - lookback ORDER BY ts`, drop rows whose key was already
handled, forget keys older than the window.
