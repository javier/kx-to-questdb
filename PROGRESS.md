# Progress log

Newest first. Times UTC.

## 2026-12-01

### In flight
- Blind baseline translation of all 84 q queries by a separate agent that
  cannot see KX's DuckDB/SQL translations or the reference outputs. Output:
  `translations/v0-blind.psv` + notes. Will be scored with the harness.

### Dashboard converter groundwork (Phase 3)
- `dashboards/MAPPING.md`: every KX component, ChartGL layer, Datagrid
  feature, ViewState and data source type mapped to notebook cells, charts,
  variables and refresh, each with fidelity and a cited KX source file.
- `dashboards/convert.py` (stdlib, deterministic): KX dashboard JSON to one
  `apply_notebook_state` payload per screen, a console import file, and a
  report. q queries are not translated: each becomes a `TODO(translate)`
  placeholder with the original q, so the kdb skill and harness handle them.
  `--check` validates against the tool schema and the example notebooks.
- Fixture `dashboards/fixtures/taq_market_monitor.kx.json` (written from the
  schema, two screens, gaps on purpose) converts and passes `--check`; also
  tried on three dashboards produced by KX's own `generate.js`.
- Gaps: heatmap, gauge, radar, sankey, sunburst, 3D, maps, graph fall back
  to tables; write-back, actions, notifications, popups are reported only;
  streaming becomes 1s polling.
- Unverified until tried in a live console: `false` refresh values in the
  export, grid `h` unit, highlight rules in the export, import id clashes.

### Skill and harness extras
- `skills/kdb-to-questdb/SKILL.md` started: type mapping (checked against the
  QuestDB data types page: BYTE/SHORT/BOOLEAN not nullable, BYTE signed),
  schema and load rules, row order, attributes to posting index, architecture
  mapping. Query mapping section waits for harness evidence.
- Harness `--hint no_index|no_covering` (`HINT=` in run-harness.sh) injects
  an optimizer hint into every SELECT; smoke 1-4 pass with `no_index` too.

### Validation harness (Phase 2 groundwork)
- `scripts/harness.py`: runs each QuestDB translation through `/exp` and
  compares with the reference CSV following KX's `compareOutput.q` rules
  (row count, column names as a set, cells in row order, floats within 5e-5,
  plus a 1e-6 relative tolerance). Normalises engine representation: q
  timespans, times and ISO timestamps all become ns since midnight;
  booleans; nulls/NaN; surrounding whitespace.
- Queries with an empty `sortby` in `querymeta.psv` (20, 21, 34-36, 76, 77)
  have no defined order and are compared as multisets.
- An ordered mismatch is re-checked ignoring order and reported as `ORDER`
  when only the order differs (files up to 200 MB).
- `scripts/run-harness.sh NAME [IDX]` runs it on the playground and writes
  `/data/harness/NAME/{results.jsonl,summary.json,harness.done}`.
- Smoke translations 1-4 (`translations/smoke.psv`) all PASS in row order,
  including 759,435 trades: QuestDB's timestamp order with arrival-order ties
  reproduces kdb's `time`-sorted table exactly when loaded in file order.
- Negative test (`translations/negative.psv`) is caught: reordered rows ->
  ORDER, price off by 0.1% -> FAIL with row and column, missing column ->
  FAIL.

### QuestDB load
- `scripts/load_questdb.py`: server-side `INSERT ... SELECT FROM
  read_parquet()` in file order. `trade` 759,435 rows and `quote` 9,168,839
  rows match Parquet; 13 s total. `time` = date + timespan as TIMESTAMP_NS
  (designated, New York wall clock as in kdb); other timespans also
  TIMESTAMP_NS; char/string columns SYMBOL; posting index on `sym`.
- `master` (87) and `exnames` (19) as plain tables; `timeBuckets` (7) as a
  table with designated `bound`, so q `bin` can become an ASOF JOIN.
- Parameter symbols: freqInstr ZSL and infreqInstr ZJK exist. The list
  parameters contain deliberate non-existent lowercase symbols and the
  1000-list repeats 101 distinct values.

### Phase 0 reference results
- NYSE TAQ `tiny` (Z symbols), 2026-07-01: PSV 861 MB, Parquet 520 MB.
- DuckDB reference outputs for 84/84 queries in
  `/data/taq/tiny/reference/20260701/output/DuckDB_Index_` (1.6 GB).
- Queries 24-29 (PIVOT) failed in KX's runner: DuckDB rejects bound
  parameters in dynamic PIVOT. Fixed by `scripts/duckdb_inline_params.py` +
  `scripts/phase0-pivots.sh` (parameters inlined, same solution settings).
- Long jobs now signal completion with marker files watched by
  `scripts/waitfor.sh` (two missed completions earlier today).
