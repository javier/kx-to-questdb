# kdb-to-questdb plugin

Agent-assisted migration from kdb+ to QuestDB for Claude Code. The model
plans, translates q and diagnoses; every data movement and every check is a
deterministic script.

## Install

```
/plugin marketplace add javier/kx-to-questdb
/plugin install kdb-to-questdb@kx-to-questdb
```

Requirements where the scripts run: [uv](https://docs.astral.sh/uv/) (the
scripts declare Python 3.12+ and pinned dependencies: questdb 6.1.0, pyarrow
26.0.1, numpy 2.5.5, pandas 3.1.1; uv installs them and the Python), and
QuestDB 10.2+ with `cairo.sql.copy.root` pointing at a directory that holds
the export. For a remote runner: ssh and rsync. Recommended: the `questdb`
skill (QuestDB SQL syntax and traps), and the QuestDB MCP server for the
dashboards step.

## What is in it

| Part | What it does |
|---|---|
| `skills/migrate` | The end to end flow, the migration directory layout, `kdbmig.json` |
| `skills/discover` | Optional: log a day of a replica's traffic to find the q in use and the clients (needs the owner's agreement) |
| `skills/capture` | Collect tables, meta, data, q functions and reference outputs from kdb+: over IPC, or with one generated q command on the kdb+ host |
| `skills/assess` | Plan the schema from a kdb+ export plus `meta` output |
| `skills/load` | Restage, load with server-side SQL, verify every column |
| `skills/translate` | Run q-translator agents over the query inventory; the idiom check sends generic SQL back |
| `skills/validate` | Harness against kdb+ output, fix rounds, report; the scheduled shadow comparison during the parallel run |
| `skills/replay` | Feed handler replay over QWP, views, comparison with history; the tickerplant bridge for the parallel run, refills |
| `skills/dashboards` | KX Dashboards to Web Console notebooks |
| `skills/clients` | What each feed handler, subscriber and query client becomes, with code for its owner |
| `skills/permissions` | kdb+ users, handler checks and entitlement tables to QuestDB Enterprise users, groups, grants and row filters, applied and verified |
| `skills/kdb-to-questdb` | Type and query mapping knowledge, validated on 84 + 21 queries |
| `agents/q-translator` | Translates q to QuestDB SQL (or a Python port when SQL cannot express it), blind to reference outputs |
| `bin/kdbmig` | Runs the scripts locally or on a remote host over SSH |
| `scripts/` | capture (with `q/kdbmig_capture.q`), workload (with `q/kdbmig_listen.q`), assess, stage, load, verify_load, idioms, harness, qsql, qpy, replay, bridge, shadow, convert_dashboard, fill_translations, permissions, export_schema, cleanup; the `kdbmig/` library (IPC client, journal, subscriber) |

Start with `/kdb-to-questdb:migrate`.

## Inputs from the kdb+ side

The plugin never asks anyone to write q. The capture step collects, from
the customer's kdb+, each table's data (Parquet or q CSV), its `meta`, the
source of the q functions and the output of each query to migrate: over IPC
when the plugin can reach kdb+, otherwise with `kdbmig_capture.q`, which the
user runs on the kdb+ host with one command. A customer's own Parquet export
works too.

## Type and format handling

assess maps every q type, with or without `meta`: boolean, guid, byte,
short, int, long, real, float, char, symbol (SYMBOL or VARCHAR by
cardinality), string, timestamp, month, date, datetime, timespan, minute,
second, time (time of day plus the partition date becomes TIMESTAMP_NS;
durations stay LONG nanoseconds), numeric lists (DOUBLE[]), byte lists. It
handles raw q epochs (integers since 2000.01.01), unsigned bytes written
as signed, nulls in types QuestDB cannot hold null, and QuestDB
`read_parquet` limits found by probing 10.2 (no 16-byte binary, integer
lists read wrong, an empty list reads as `[null]`) by restaging those
columns first. verify_load proves the result column by column.

Tested on the NYSE TAQ benchmark data and on two synthetic exports built
to differ from it and from each other (`tests/synthetic`, `tests/schema2`).
The repository README explains the whole method, the validation rules and
the QuestDB behaviours the scripts work around.
