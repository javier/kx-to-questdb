# kx-to-questdb

PoC of an agent-assisted migration from kdb+ to QuestDB: a translation
skill, deterministic scripts that move and verify data, a shadow-query
validation harness, a tickerplant replacement over QWP, and a KX Dashboards
converter. No kdb+ binary is used anywhere (see Licensing).

## Results so far (NYSE TAQ `tiny`, 2026-07-01: 759,435 trades, 9,168,839 quotes)

| What | Result |
|---|---|
| Blind translation of KX's 84 TAQ benchmark q queries (agent could not see any other engine's translation or the reference outputs) | 67/84 against KX's DuckDB outputs; 83/84 against the reference corrected to q semantics. The one real error: a float32 `sum` |
| After that one fix (`translations/v1.psv`) | 84/84 |
| Held-out set: 21 new q queries written for this PoC (`heldout/`) | 21/21 with the skill and 21/21 without |
| KX's own DuckDB reference outputs | 16 of 84 depart from the q queries (pivot names, NaN from 0/0, missing or unstable ORDER BY); corrected copies in `scripts/duckdb_qsemantics.py` |
| Tick replay through QWP (09:30 to 10:00, one Python sender) | 1,220,923 ticks at about 51,500 ticks/s, identical to history row by row and in order |
| Index variants (posting, `/*+ no_index */`, covering) | 84/84 identical results in all three; index wins on selective single-symbol queries, a full scan wins on wide multi-symbol aggregations (`results/index-experiment-table.md`) |
| KX Dashboards fixture | converted to two notebooks; 10 of 11 cell queries translated and run on the data |

What the numbers say: a capable model that checks its own work translates
these q queries well with or without the skill. The value is in the
verification loop. The harness found the one real translation error, and
it found that the reference everyone would reach for (KX's DuckDB
translations, which the benchmark repo requires to match q output) is wrong for 16 of the
84 queries. A migration that trusts an unverified reference
would "fix" correct translations into wrong ones.

## Workflow

1. **Assess and export.** Schemas and data from the kdb+ estate; history
   as Parquet (here: KX's `taqToParquet` over NYSE TAQ PSVs).
2. **Load.** `scripts/load_questdb.py`: server-side `INSERT ... SELECT FROM
   read_parquet()` in source row order. Designated timestamp = partition
   date + q timespan as `TIMESTAMP_NS`; char and symbol columns as SYMBOL;
   `g#`/`p#` sym as a posting index. Lookup dictionaries become tables.
3. **Translate.** An agent with `skills/kdb-to-questdb/SKILL.md` and the
   `questdb` skill translates q to QuestDB SQL.
4. **Verify.** `scripts/harness.py` runs every translation and compares
   with the reference output: row count, column names, cells in order,
   float tolerance, normalised temporals and nulls, order-only differences
   reported separately. Check the reference against q semantics too.
5. **Replace the plumbing.** `scripts/tick_replay.py` shows feed handlers
   publishing over QWP instead of `.u.upd`, the WAL instead of the
   tickerplant log, and materialized views (1 minute bars, latest quote
   per symbol) instead of RDB-side state. No end of day process.
6. **Dashboards.** `dashboards/convert.py` turns KX Dashboards JSON into
   QuestDB Web Console notebooks, leaving q queries as `TODO(translate)` for
   step 3 and reporting every component without an equivalent.

## Layout

| Path | Contents |
|---|---|
| `skills/kdb-to-questdb/` | The migration skill: types, load, row order, query mapping table, validation rules, architecture |
| `scripts/` | Loader, harness, reference builders, replay, index experiment, helpers |
| `translations/` | Translation sets and the translating agents' notes |
| `heldout/` | Held-out q queries, metadata, and their q-semantics DuckDB references |
| `dashboards/` | KX Dashboards to notebook mapping, converter, fixture |
| `PROGRESS.md` | Chronological log with evidence for every claim |
| `vendor/` | `NYSETAQBenchmarks` and `kx-skills` (Apache 2.0, KX) as read-only submodules |

## Licensing

KX repositories used here are Apache 2.0 (`NYSETAQBenchmarks`, `kx-skills`,
`taq`) and are credited as such. No result here was produced with a KX binary: every reference result comes from
DuckDB queries checked against q semantics, and no kdb+ versus QuestDB
performance numbers exist or will be published from this work.
