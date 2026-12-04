# Questions the agent may ask

The same tables as the README's "What the agent will ask you"
(tests/unit/test_questions.py keeps them equal). Ask a question only
when you cannot work out the answer; when you do ask, start with its ID
and this wording, then the facts that decide it and your recommendation.
A question not listed here is a gap: ask it, and note it in the journal.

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
