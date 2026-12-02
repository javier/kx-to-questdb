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

## The plugin

Everything a migration needs is a Claude Code plugin in `plugin/` (see
`plugin/README.md`):

```
/plugin marketplace add javier/kx-to-questdb
/plugin install kdb-to-questdb@kx-to-questdb
```

Then `/kdb-to-questdb:migrate`. The model does the judgement work (schema
decisions with the user, q to SQL translation, diagnosis); scripts do every
data movement and every check, for any kdb+ schema:

1. **Assess** (`assess.py`): a kdb+ export (Parquet or q CSV, HDB date
   partitions) plus `meta` output becomes a manifest: q type to QuestDB
   type per column, designated timestamp, partitioning, index, the export's
   row order, and which files need restaging.
2. **Load** (`stage.py`, `load.py`, `verify_load.py`): restage what
   `read_parquet` cannot read correctly, load with server-side SQL in export
   order, then verify every column against the export with exact checksums.
3. **Translate**: `q-translator` agents write one SQL file per q query,
   checking each on the live tables, blind to the kdb+ outputs.
4. **Validate** (`harness.py`): every translation against the kdb+ output,
   row by row; failure records drive fix rounds; a report classifies what
   is left.
5. **Replay** (`replay.py`): ticks published over QWP as feed handlers
   would, materialized views for RDB-side state, live tables compared with
   history row by row.
6. **Dashboards** (`convert_dashboard.py`, `fill_translations.py`): KX
   Dashboards to Web Console notebooks.

## Layout

| Path | Contents |
|---|---|
| `plugin/` | The Claude Code plugin: skills, q-translator agent, `kdbmig` runner, scripts |
| `.claude-plugin/marketplace.json` | Marketplace entry for installing the plugin from this repo |
| `tests/synthetic/` | Non-TAQ fixture covering every q type, blind translations, end to end test |
| `examples/taq/` | TAQ benchmark as a plugin migration: overrides, views, params, dashboards fixture, runners |
| `translations/`, `heldout/`, `results/` | TAQ translation sets, held-out queries and harness results |
| `scripts/` | TAQ benchmark tooling: reference builders, DuckDB q-semantics corrections, index experiment |
| `PROGRESS.md` | Chronological log with evidence for every claim |
| `vendor/` | `NYSETAQBenchmarks` and `kx-skills` (Apache 2.0, KX) as read-only submodules |

## Licensing

KX repositories used here are Apache 2.0 (`NYSETAQBenchmarks`, `kx-skills`,
`taq`) and are credited as such. No result here was produced with a KX binary: every reference result comes from
DuckDB queries checked against q semantics, and no kdb+ versus QuestDB
performance numbers exist or will be published from this work.
