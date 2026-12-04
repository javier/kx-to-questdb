---
name: validate
description: Validate translated QuestDB SQL against kdb+ reference outputs with the shadow-query harness, run fix rounds with the q-translator agent, and write the validation report. Fourth step of a kdb+ to QuestDB migration.
argument-hint: "[max fix rounds, default 3]"
---

# Validate translations

Questions to the user: only those in `../migrate/QUESTIONS.md`, each
started with its ID and wording there ("C4. Where does the list of
q queries come from?"), and only when you cannot work out the answer.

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
tell the user which tables write-back ports will create. When the job's
real table already holds kdb+'s rows (loaded with the history), the port
validates into `kdbmig_<table>` and is compared with that loaded table, so
kdb+'s rows stay the reference (q-translator agent, write-back).

A record with a `warning` is a port slower than 2 s: send it back to the
translator (the loop must run over arrays, not DataFrame rows) even when it
passes. Timings are for planning only. Never put a kdb+ time next to a
QuestDB time in anything that leaves the migration directory: such a side
by side is a benchmark, and many kdb+ licences restrict publishing those.

References are a snapshot of kdb+ when capture ran. Once the bridge writes
live rows into the loaded tables (replay skill), a rerun of the harness
compares those snapshots with tables that have grown: a query with no upper
bound on its dates (`date>=d0`, a function that adds today) then drifts by
construction, not by translation. Before rerunning validation after the
bridge started, either capture those references again on the HDB, or check
those queries with the shadow comparison instead, and say which in
REPORT.md. Queries on fixed past dates are unaffected.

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

## During the parallel run: shadow comparison

Once the bridge feeds QuestDB live (replay skill), compare the two systems
on live data on a schedule. Pick queries users run on today's data, and
write their window with placeholders, filled per run as q literals in the q
and as SQL literals in the translation:

| placeholder | in q | in SQL |
|---|---|---|
| `{shadow_date}` | `2026.07.02` | `'2026-07-02'` |
| `{shadow_from}`, `{shadow_to}` | `2026.07.02D12:00:00.000000000` | `'2026-07-02T12:00:00.000000Z'` |
| `{shadow_from_time}`, `{shadow_to_time}` | `0D12:00:00.000000000` | the full timestamp |

Use the `_time` forms in q for tables that keep the time of day in `time`
(tickerplant, RDB and HDB tables). The window ends `--lag` before now, so
ticks in flight are not compared; it starts at midnight UTC (`--window
day`) or a span before its end.

```
kdbmig run shadow --kdb gateway:5010 --queries shadow.jsonl --translations translations --out shadow \
  --bridge-state bridge_state.json --window 5m --lag 1m --every 5m [--runs 3]
```

The scheduling is built in: `--every` repeats, `--runs` stops after N,
`--lag` leaves ticks in flight out of both sides, `--window` sets the span
(`day` = since midnight UTC). Do not write a scheduler script around it.
Run it against the gateway (it sees RDB and HDB), as a service or from
cron without `--every`. Always pass `--bridge-state`: a window QuestDB does
not fully hold (before the bridge's coverage starts that day, across a gap
it recorded) is logged as NOT COVERED with the reason, never compared and
never counted as drift, and a `day` window starts where QuestDB is
complete. Each run writes both sides' results and `results.jsonl` under
`shadow/<run>/`, adds a line to `shadow/history.jsonl`, and journals every
query that drifted; the exit code is 1 when the last run drifted. Drift on
one query is a translation to look at with the failure record. If kdb+ runs
in local time, give `--kdb-utc-offset`.

The q side of a shadow query calls the customer's q as it is (the function,
the gateway call) and only cuts the window, for example
`select from .api.tradesAll[.z.d;`IBM] where time within ({shadow_from_time};{shadow_to_time})`.
Never re-implement the function's logic in the q: the comparison would then
be against the copy, not against what users get.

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
