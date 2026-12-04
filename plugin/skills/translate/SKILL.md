---
name: translate
description: Translate a kdb+ migration's q queries to QuestDB SQL with q-translator agents, one file per query, blind to the kdb+ reference outputs. Third step of a kdb+ to QuestDB migration, after load.
argument-hint: "[query ids, default all without a translation]"
---

# Translate q queries

Questions to the user: only those in `../migrate/QUESTIONS.md`, each
started with its ID and wording there ("C4. Where does the list of
q queries come from?"), and only when you cannot work out the answer.

Inputs in the migration directory: `queries.jsonl`, `assessment.md`,
`params.json`, loaded tables. Output: `translations/<id>.sql`, or
`translations/<id>.py` (a Python port) for q that SQL cannot express.

## Query inventory

If `queries.jsonl` does not exist yet, build it with the user from wherever
their q lives (gateway functions, dashboard queries, scripts). One JSON line
per query: `{"id": "vwap_by_sym", "q": "select ...", "ordered": true,
"description": "..."}`. Ids become file names: letters, digits, `_`, `-`.
Set `ordered: false` only when the q result order is not defined. Variables
the queries use go in `params.json`.

When a query calls q functions (gateway functions, analytics, end of day
jobs), put their q source in a `functions` field on that line: with the
source, a translator can port what SQL cannot express to Python
(`translations/<id>.py`); without it, the query can only be skipped.

## Run the translators

1. List the ids to translate: all ids in queries.jsonl without a file in
   `translations/`, or `$ARGUMENTS`.
2. Split them into batches of about 10 to 15, grouping queries on the same
   tables. Start one `kdb-to-questdb:q-translator` agent per batch, at most
   4 at a time. Give each:
   - the migration directory (absolute path) and its batch of ids,
   - that the QuestDB instance is reachable with `kdbmig run qsql`,
   - nothing from `reference/`. Do not paste reference rows into prompts.
3. When they finish, check every id has a file, then run
   `kdbmig run idioms translations`. It flags generic SQL where QuestDB has
   its own construct (time buckets without `SAMPLE BY`, the last row per key
   without `LATEST ON`, ranges without TICK, values formatted into a port's
   SQL) and the QuestDB 10.2 predicate-order bug. Send every id it reports
   as `FIX` or `ERROR` back to a translator with its message; `JUSTIFIED`
   means the file explains in an `idiom:` comment why the construct does not
   fit, which you read and accept or question. Do not start validation
   while anything is flagged.
4. List the skipped ones with their reasons and the ported ones (`.py`).
   Ports are code that runs against the customer's QuestDB: show the user
   each one, and every write-back port's target table, before validation
   runs them.

The translators never see kdb+ output. Validation is the next step:
`/kdb-to-questdb:validate`.
