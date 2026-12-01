# KX Dashboards to QuestDB notebooks

Phase 3 groundwork:convert a KX Dashboards JSON file into
QuestDB Web Console notebooks. The layout, charts, tables, variables and
refresh rates are converted mechanically; the q queries are not. Each one is
left as a `TODO(translate)` placeholder for the `kdb-to-questdb` skill, and
the harness validates the translations.

- `MAPPING.md`: what maps to what, with fidelity and the KX source for each fact
- `convert.py`: the converter (Python 3, standard library only, deterministic)
- `fixtures/taq_market_monitor.kx.json`: a hand-written KX dashboard over NYSE
  TAQ `trade` and `quote`, two screens, with components that have no
  notebook equivalent (Gauge, Heatmap, Radar, Dataform, Button, a Baseline
  layer, actions, a notification, streaming, analytic and virtual sources)
- `fixtures/taq_market_monitor.*`: its converted outputs

## Usage

```bash
python3 dashboards/convert.py dashboards/fixtures/taq_market_monitor.kx.json --check
python3 dashboards/convert.py my-dashboard.json -o out/ --check
```

Outputs, named after the input file:

| File | Content |
|---|---|
| `<stem>.<n>-<screen>.apply.json` | the arguments for the QuestDB MCP tool `apply_notebook_state`, one per KX screen. Set `buffer_id` from `create_notebook(label)` first |
| `<stem>.export.json` | the same notebooks in the console's export format: tab bar menu > **Import tabs** |
| `<stem>.report.json`, `.report.md` | every widget with its mapping, fidelity, grid position and notes; every data source with its verbatim q, parameters and refresh; every ViewState and its variable; the gap list |

`--check` fails (exit 1) unless the apply payloads match the
`apply_notebook_state` input schema (keys, enums, sizes, one chart query per
statement) and the export uses only key paths and value types found in the
two example notebooks under `~/.claude/skills/questdb/references/examples/`
(`--examples DIR` to point elsewhere). It also asserts that every SQL
statement still carries `TODO(translate)` and that the report's q is
byte-identical to the dashboard's.

## Workflow

1. Run `convert.py` and read `report.md`.
2. Translate each data source's q with the `kdb-to-questdb` skill, using the
   variable names in the cell headers (`@Filters_sym`, ...), and validate it
   with the harness. Put the SQL in a JSON map `{source name: sql}` and run
   `fill_translations.py MAP.json *.apply.json --host H:9000 --set
   "Filters_sym='ZSL'"`: it replaces each placeholder, keeps the comment
   header, runs every read query with a DECLARE block of the notebook
   variables, and writes `*.translated.apply.json`. Keep one statement per
   chart query. Chart columns must match the KX column names listed in the
   cell header, or update `chart_config`. The fixture's map is
   `fixtures/taq_market_monitor.translations.json`: 10 of the 11 cell
   queries translated and run on the TAQ data; the analytic `.taq.volBySym`
   stays TODO because its q body is not in the dashboard. `symList`,
   `addNote` and `spreadAlert` are translated too but have no cell (dropdown
   values, write-back and alerts are gaps).
3. Apply: `create_notebook`, then `apply_notebook_state` with the payload, or
   import the export file. The notebooks open in a background tab.

## Limits

- No query translation, by design. Until step 2, chart cells draw nothing
  and tables show one `todo` row.
- Inputs become plain `{name, value}` variables. Typed variables (list
  pickers fed by a query, text boxes) and the notebook time range exist on
  newer consoles but are not emitted.
- Streaming becomes 1s polling. Incremental update queries, actions,
  selection to ViewState, notifications, popups and write-back forms have no
  equivalent; they are listed as gaps.
- Layout is approximate: 36 KX columns become 12, KX rows (relative heights)
  become fixed pixels, containers are flattened, and cells are packed top-down
  so none overlap.
- Number formats, display names, hidden columns, footers and sort order are
  reported as SQL work, not applied.
- Several values are judgement calls and flagged as inferred in `MAPPING.md`
  and the report: hex to hue colours, `identity_columns` for change
  highlighting, the unit of `NOW-x`, the grid unit height, ChartJS/ChartIQ
  layer columns.
- The export's buffer ids (`900001`, ...) and positions are arbitrary. Whether
  an import with a clashing id overwrites an existing tab is unverified;
  prefer `apply_notebook_state` on a fresh notebook.

## Credits

KX Dashboards field names and semantics come from the KX Dashboards skills in
[KxSystems/kx-skills](https://github.com/KxSystems/kx-skills) (Apache 2.0,
copyright KX), vendored read-only in `../vendor/kx-skills`. No KX code is
included. KX Dashboards itself was not installed or run.
