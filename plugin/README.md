# kdb-to-questdb plugin

Agent-assisted migration from kdb+ to QuestDB for Claude Code. The model
plans, translates q and diagnoses; every data movement and every check is a
deterministic script.

## Install

```
/plugin marketplace add javier/kx-to-questdb
/plugin install kdb-to-questdb@kx-to-questdb
```

Requirements where the scripts run: Python 3.10+, [uv](https://docs.astral.sh/uv/)
(for scripts with dependencies: pyarrow, the QuestDB Python client), and
QuestDB 10.2+ with `cairo.sql.copy.root` pointing at a directory that holds
the export. For a remote runner: ssh and rsync. Recommended: the `questdb`
skill (QuestDB SQL syntax and traps), and the QuestDB MCP server for the
dashboards step.

## What is in it

| Part | What it does |
|---|---|
| `skills/migrate` | The end to end flow, the migration directory layout, `kdbmig.json` |
| `skills/assess` | Plan the schema from a kdb+ export plus `meta` output |
| `skills/load` | Restage, load with server-side SQL, verify every column |
| `skills/translate` | Run q-translator agents over the query inventory |
| `skills/validate` | Harness against kdb+ output, fix rounds, report |
| `skills/replay` | Feed handler replay over QWP, views, comparison with history |
| `skills/dashboards` | KX Dashboards to Web Console notebooks |
| `skills/kdb-to-questdb` | Type and query mapping knowledge, validated on 84 + 21 queries |
| `agents/q-translator` | Translates q to QuestDB SQL, blind to reference outputs |
| `bin/kdbmig` | Runs the scripts locally or on a remote host over SSH |
| `scripts/` | assess, stage, load, verify_load, harness, qsql, replay, convert_dashboard, fill_translations |

Start with `/kdb-to-questdb:migrate`.

## Inputs from the kdb+ side

The plugin never runs q. The customer provides, from their kdb+ system:

- each table exported as Parquet (or q CSV), one directory per table, with
  HDB partition dates in the path (`trade/date=2026-07-01/...`);
- `meta <table>` output for each table;
- the q queries to migrate, and their outputs saved as CSV (see the
  validate skill for the q to run).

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
