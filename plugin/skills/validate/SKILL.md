---
name: validate
description: Validate translated QuestDB SQL against kdb+ reference outputs with the shadow-query harness, run fix rounds with the q-translator agent, and write the validation report. Fourth step of a kdb+ to QuestDB migration.
argument-hint: "[max fix rounds, default 3]"
---

# Validate translations

## Reference outputs

`reference/<id>.csv` is the kdb+ result of each query. The capture step
writes them (`/kdb-to-questdb:capture`: `capture reference` over IPC, or
`kdbmig_capture.q -queries` on the kdb+ host), with q variables already
defined in the process the queries run in (usually the gateway).

Results that are reals (for example `sum` over a real column, which q
returns as a real accumulated in single precision) differ in their last
digits with summation order: give those queries `"float_rel": 1e-4` in
queries.jsonl.

Nested columns (lists per row) do not save to CSV: those queries need a
different comparison and are reported, not guessed. If the reference comes
from anything other than kdb+ (another engine, a hand-written expectation),
it must be checked against q semantics before it is trusted: on KX's own
TAQ benchmark, 17 of 84 DuckDB references departed from q.

## Run the harness

With a remote runner, push queries, params, translations and references
first (`kdbmig push`). Then:

```
kdbmig run harness --queries queries.jsonl --translations translations --reference reference --params params.json --out runs/<n>
```

Statuses: PASS, ORDER (same rows, different order), FAIL (first differing
row and column), ERROR (QuestDB rejected the SQL, or a Python port raised:
the record names the port line), MISSING, SKIP, NOREF.
Fetch `runs/<n>/results.jsonl` back if remote.

Python ports (`translations/<id>.py`) run in the harness with the same
comparison. A write-back port (it sets `RESULT_SQL`) writes to QuestDB: the
harness runs it twice, then compares what `RESULT_SQL` reads back, so a port
that duplicates rows on a rerun fails. Its reference is the q table the job
leaves behind (`select from <table>` after running it on the kdb+ side). Run
the harness only against a QuestDB where those writes are acceptable, and
tell the user which tables write-back ports will create.

## Fix rounds

Up to `$ARGUMENTS` rounds (default 3). Each round:

1. Collect ids with FAIL, ERROR or ORDER.
2. Start `kdb-to-questdb:q-translator` agents for them (batches of 10 or
   fewer), each with the migration directory, its ids, and the path of the
   round's results.jsonl. The failure records are the only reference
   information they get.
3. Rerun the harness into `runs/<n+1>`.

Stop early when nothing improves between two rounds.

## Diagnose what is left

For each remaining failure, look at the q query, the translation, the
failure record and, now, the reference file. Classify it:

- translation error the agent could not fix: say what is wrong;
- reference suspect: the reference does not follow q semantics (only when
  it was not produced by kdb+);
- needs the customer: q behaviour that depends on their environment, server
  functions, or data quirks.

## Report

Write `REPORT.md`: counts per status for the first and last round, per query
id the final status and classification, every SKIP with its reason, and the
SQL changes made in fix rounds (`git diff` of translations/ if the directory
is under git). Record each classification in the journal
(`kdbmig journal add --step validate --actor agent --subject query:<id>
--action classify --status "<class>" --note "<why>"`), run
`kdbmig journal render`, and link MIGRATION_LOG.md from REPORT.md: it holds
every query's history across rounds, with the SQL of each version and the
translator's notes. Update STATUS.md.
