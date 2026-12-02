---
name: translate
description: Translate a kdb+ migration's q queries to QuestDB SQL with q-translator agents, one file per query, blind to the kdb+ reference outputs. Third step of a kdb+ to QuestDB migration, after load.
argument-hint: "[query ids, default all without a translation]"
---

# Translate q queries

Inputs in the migration directory: `queries.jsonl`, `assessment.md`,
`params.json`, loaded tables. Output: `translations/<id>.sql`.

## Query inventory

If `queries.jsonl` does not exist yet, build it with the user from wherever
their q lives (gateway functions, dashboard queries, scripts). One JSON line
per query: `{"id": "vwap_by_sym", "q": "select ...", "ordered": true,
"description": "..."}`. Ids become file names: letters, digits, `_`, `-`.
Set `ordered: false` only when the q result order is not defined. Variables
the queries use go in `params.json`.

## Run the translators

1. List the ids to translate: all ids in queries.jsonl without a file in
   `translations/`, or `$ARGUMENTS`.
2. Split them into batches of about 10 to 15, grouping queries on the same
   tables. Start one `kdb-to-questdb:q-translator` agent per batch, at most
   4 at a time. Give each:
   - the migration directory (absolute path) and its batch of ids,
   - that the QuestDB instance is reachable with `kdbmig run qsql`,
   - nothing from `reference/`. Do not paste reference rows into prompts.
3. When they finish, check every id has a file, and list the skipped ones
   with their reasons.

The translators never see kdb+ output. Validation is the next step:
`/kdb-to-questdb:validate`.
