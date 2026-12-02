# KX Dashboards to QuestDB Web Console notebooks: mapping

What `convert.py` does with each part of a KX Dashboards JSON file, and why.

## Sources and attribution

KX facts come from the KX Dashboards skills that KX publishes in
`KxSystems/kx-skills` (Apache 2.0, copyright KX), vendored read-only at
`vendor/kx-skills/plugins/kx-dashboards-knowledge/skills/`. Paths below are
relative to that directory. No KX code is copied into `convert.py`; the
converter only reads the documented JSON field names.

Notebook facts come from:

- `~/.claude/skills/questdb/references/dashboards-mcp.md` (cited as **MCP doc**)
- the input schema of the QuestDB MCP tool `apply_notebook_state` (cited as
  **apply schema**; read from the tool definition, the tool was not called)
- the two console exports in `~/.claude/skills/questdb/references/examples/`
  (`fx-live-dashboard.json`, `monitoring-dashboard.json`, cited as **examples**)

The section "Pending: notebook dashboards" also cites the tool definitions
of an unmerged console pull request (questdb/ui #635); `convert.py` does not
use them yet.

Anything marked **(inferred)** was not read in a source; it is a judgement
the converter makes and the report flags.

## Dashboard structure

| KX | Source | Notebook | Fidelity |
|---|---|---|---|
| Dashboard envelope (`id`, `name`, `screens`, `data`, `viewState`, `notifications`) | `kx-dashboard-core/SKILL.md`, "Top-Level Dashboard Envelope" | one notebook (tab) per screen; `data` feeds cells, `viewState` feeds `variables` | direct |
| `screens[]` + `screenDetails[]` | `kx-dashboard-core/SKILL.md`, "Screen" | one `apply_notebook_state` payload per screen; all screens as rows of one import file | direct |
| Tab label | | `<dashboard name> \| <screen name>`, or the dashboard name when there is one screen | direct |
| Widget grid: 36 columns x 24 rows, `layout {row, column, rowSpan, colSpan}` | `kx-dashboard-core/SKILL.md`, "Widget Wrapper" | `layout_mode: "grid"`, 12 columns: `x = round(column / 3)`, `w = round(colSpan / 3)` clamped to 1..12 (MCP doc, "Rules That Bite") | partial |
| Row height (`rowHeight: 25`, `relativeHeight: true`) | `kx-dashboard-core/SKILL.md` envelope | `result_height = rowSpan x 25px`, raised to 296px for charts and 100px for tables (apply schema); markdown `editor_height` at least 86px (MCP doc) | partial: `relativeHeight` scales KX rows to the viewport, notebooks use fixed pixels |
| Vertical order | | cells sorted by KX (row, column), then packed top-down per column so none overlap; grid `y` is in the console's grid units, about 30px each **(inferred** from the examples, e.g. 296px + 72px editor gives `h: 12`) | partial |
| `popups[]` | `kx-dashboard-core/SKILL.md` envelope | not converted, listed as a gap | none |
| `dashboardTheme`, CSS, borders, `advancedCss` | `kx-dashboard-core/SKILL.md` envelope | dropped; the console has its own theme | none |

## Components

Registry keys and `definitionId` values are from `kx-dashboard-core/SKILL.md`,
"Component Registry". `BasicComponents` is split by `definitionId`.

| KX component (`key` / `definitionId`) | KX source | Notebook cell | Chart type | Variable | Fidelity |
|---|---|---|---|---|---|
| ChartGL `669` | `kx-chartgl/reference/component-schema.md` | `sql`, mode `draw`, one statement per layer group | per layer, see next table | | direct |
| ChartJS `1007` | `kx-specialist/reference/component-schemas.md`, "Visualization-Only Reference" | `sql`, `draw` | `line`, y = all numeric **(inferred**: layer schema not documented) | | partial |
| ChartIQ `79` | same | `sql`, `draw` | `candlestick`, ohlc guessed as open/high/low/close **(inferred)** | | partial |
| PieJS `1009` | `kx-pie/reference/component-schema.md` | `sql`, `draw` | `pie`: `x_column = DataSet.Label`, `y_columns = [Layers[0].Segment]` | | direct (extra rings and donut hole dropped) |
| Datagrid `21` | `kx-datagrid/reference/component-schema.md` | `sql`, mode `run`, `highlight_config` | | | direct |
| Datatable (pivot grid) `3` | `kx-query/reference/pivot-grid.md` | `sql`, `run`; the pivot moves into the translated SQL (`PIVOT`) | | | partial |
| Text `17` (static `HtmlText`) | `kx-text/SKILL.md` | `markdown` (HTML converted to markdown) | | | direct |
| Text `17` with `Data` + `Template` (KPI tile) | `kx-text/SKILL.md`, "Single-value stat / KPI tile" | `sql`, `run` table of the first row; template kept in the report | | | partial |
| Text `17` with a ViewState-only `Template` | `kx-text/SKILL.md`, "ViewState interpolation" | `markdown` naming `@variable` (markdown does not interpolate) | | | partial |
| Dropdown `16` | `kx-dropdown/reference/component-schema.md` | entry in a "Parameters" markdown cell | | plain variable from `SelectedValue`; value list query reported for typed `list` variables on newer consoles (MCP doc, "Newer consoles") | partial |
| DatePicker `15` | `kx-datepicker/reference/component-schema.md` | Parameters cell | | variable from `SelectedDate`; the notebook time range (`@timeFilter`) on newer consoles is the better target | partial |
| TextInput `33` | `kx-textinput/SKILL.md` | Parameters cell | | variable from `Basics.Text` (a `text` variable on newer consoles) | direct |
| SelectionControls `34` | `kx-selectioncontrols/SKILL.md` | Parameters cell | | variable from `SelectedValue` | partial |
| PlayBack `47` | `kx-playback/SKILL.md` | Parameters cell | | variable from `Selected`; replay by editing it, like `@asof` in the FX example (MCP doc) | partial |
| Tabs `26`, Accordion `56` | `kx-tabs/reference/component-schema.md`, `kx-accordion/reference/component-schema.md` | flattened: one `## <tab>` markdown cell per tab, children below it | | | partial |
| Panel `50`, FlexPanel `1011`, OverlayPanel `57` | `kx-dashboard-core/SKILL.md` "Widget Wrapper", `kx-flex-panel/SKILL.md` | flattened into the container's rectangle; children assumed on a 36x24 grid inside it, FlexPanel children flowed left to right **(inferred)** | | | partial |
| Gauge `11178` and the gap components below | see Gaps | fallback cell | | | none |

### ChartGL layers

Layer fields from `kx-chartgl/reference/component-schema.md`, "Layers".
Notebook chart types from MCP doc, "Charts", and the apply schema enum.

| KX `_Type` | Condition | Notebook query `type` | Notes |
|---|---|---|---|
| `Line` | `Line.Interpolation.Interpolation` = `Linear` or `Monotone`, `Fill` = `No Fill` | `line` | Monotone drawn straight; `LineStyle` dashes dropped |
| `Line` | `Fill` = `Solid`, `Gradient`, `Above` or `Below` | `area` | |
| `Line` | `Interpolation` = `Stepped` | `stepLine`, or `stepArea` when filled | |
| `Bar` | | `bar` | `BarOrientation: Horizontal` drawn vertical |
| `Bar` | any axis with `Stacked: true` | `stackedBar` | single-query only (MCP doc); downgraded to `bar` when the cell has several statements |
| `Waterfall` | | `bar` | running totals must move into SQL |
| `Bubble` | | `scatter` | radius column dropped; single-query only, downgraded to `line` in multi-statement cells |
| `Candlestick` | `Open`, `High`, `Low`, `Close` fields | `candlestick` with `ohlc` mapping | MCP doc: candlesticks need explicit `ohlc` |
| `Bounds`, `Baseline`, `Heatmap` | | dropped, reported | a baseline can be a constant column in SQL |

Layer grouping: layers with the same data source, type, axis side and colour
column share one statement, their `YAxis` columns merged into `y_columns`.
Every group is one `;`-separated statement, because `chart_config.queries`
must have one entry per statement (MCP doc, "Rules That Bite"). The chart's
`x_column` is the first layer's `XAxis`; notebook charts share the first
query's x axis (MCP doc, "Charts"), so differing x columns are reported.

| KX chart field | Notebook | Fidelity |
|---|---|---|
| Layer `YAxisId` pointing at a `Yaxes[]` entry with `Position: "Right"` | query `axis: "right"` | direct |
| Right axis `Title.LabelString`, `Range.UseMinMax` + `Min`/`Max` | `right_axis {name, min, max}` | direct |
| Left axis range, `Logarithmic` axis type | dropped (apply schema has `right_axis` only) | none |
| `YAxis: "*"` or a pattern like `ema*` (`kx-chartgl/reference/examples.md`, Example 4) | expanded against the data source `_columns`; else `y_columns: null` (all numeric) | direct |
| `ColorData` column | `partition_by_column` **(inferred**: KX documents ColorData as colour by column) | partial |
| `Name` | query `name`; `Basics.Name` becomes the cell name (chart title) | direct |
| `OverrideRules`, layer `HighlightRules`, `Overlay`, `Annotations`, `Legend`, `FileExport` | dropped, reported | none |
| Layer `Actions` | gap | none |

### Datagrid

Fields from `kx-datagrid/reference/component-schema.md`. Highlight rules from
the apply schema (`highlight_config`).

| KX | Notebook | Fidelity |
|---|---|---|
| `Basics.Data` | cell SQL placeholder, mode `run` | direct |
| Column `HighlightChanges` / `ShowArrowsOnChange` | two `previous` rules: `gt` green, `lt` red, `display: "temporary"`; `identity_columns` from `Selection.RowSelectionColumn` or the first of `sym`, `symbol`, `ex`, `id` found among the columns **(inferred)** | partial |
| `HighlightRules` discrete with `==`, `<`, `>`, `<=`, `>=` | `value` rule `eq`/`lt`/`gt`/`lte`/`gte` | direct |
| discrete `contains`, `starts with`, `ends with` | `contains`; `matches` with `^text` / `text$` | direct |
| discrete `!=`, `Fill Left-to-Right`, `Fill Right-to-Left` | dropped, reported | none |
| gradient rule (`RuleMin`, `RuleMax`, `Palette`) | `value` `between` with `fill: "gradient"`, first and last palette colours | direct |
| `Target` other than `ConditionSource`, or `*` | `applies_to: "row"` | partial |
| `TargetElement` text, border or icon | background colour | partial |
| Hex colours | nearest console hue (red, orange, amber, lime, green, teal, blue, purple, pink, olive) by hue angle **(inferred)** | partial |
| Column min/max/range colours | `between` gradient over the column's current min..max **(inferred)** | partial |
| `DisplayName`, `Hidden`, `Format`/`Precision`, `Footer`, `SortColumn`/`SortOrder`, grouping | listed in the report as SQL work (aliases, column list, `round`, `ORDER BY`, `GROUP BY`) | partial |
| `EditMode`, `Selection.SelectedValue`, `Selection.Actions` | gaps | none |

## ViewState to notebook variables

ViewState schema from `kx-dashboard-core/SKILL.md`, "ViewState" and "Binding
Patterns"; query parameter binding from `kx-query/reference/schema.md`,
"ViewState-Driven Query Parameters". Variables from MCP doc, "Variables and
Time Range": an ordered list of `{name, value}`, sent as a `DECLARE` block
before each SELECT, referenced as `@name`, values are raw SQL expressions.

| KX | Notebook |
|---|---|
| Flat ViewState `sym` or grouped `Trade Filters/sym` | variable `sym` / `Trade_Filters_sym`: `/` and other non-identifier characters become `_`; names clashing with SQL keywords the console parser trips on (`lt`, `asof`, `sample`, ...) or the reserved `timeFrom`, `timeTo`, `timeFilter` get a `_v` suffix; duplicates ignoring case get `_2`, `_3` |
| `_settings/*` system ViewStates (`dashboardUser`, ...) | not emitted |
| ViewStates no widget, data source or template uses | not emitted, listed as unreferenced |
| Query param `"<%Group/name%>"` | `@Group_name`, shown in the cell's TODO header so the translator wires it in |
| Analytic `_analyticParams` with `isViewState` (`kx-query/reference/schema.md`, "Analytic Data Source") | same |
| Handlebars `{{vsName}}` in a Text template (`kx-text/SKILL.md`) | variable name shown in markdown, not interpolated |

Default value conversion (`_default` by `_type`):

| `_type` | Variable value | Note |
|---|---|---|
| `symbol`, `string` | `'text'` | quoted, `'` doubled |
| `int`, `long`, `float` | the number | |
| `boolean` | `true` / `false` | |
| `list` (+ `_listtype`) | `('a', 'b')` for `IN @var` (MCP doc) | |
| `date` | `'2024-01-02'` from kdb `2024.01.02` | a date string works as a TICK interval: `WHERE time IN @d` |
| `timestamp`, `datetime`, `time`, `second`, `minute`, `timespan` | ISO string literal, `D` separator turned into `T` | relies on QuestDB casting strings in timestamp comparisons **(inferred)** |
| `month` | `'2024-01'` | an interval string **(inferred)** |
| `dict` | JSON text in quotes, reported | no SQL equivalent |
| `_rolling: true`, `NOW` | `now()` | |
| `NOW-hh:mm:ss.sss` | `dateadd('s', -n, now())` (or `'T'` milliseconds) | |
| `NOW-x` | `dateadd('d', -x, now())` | unit of `x` is not documented; days **(inferred)** |

The `apply_notebook_state` this converter targets takes only `{name, value}`.
Newer consoles add typed variables (`expression`, `text`, `list` fed by a
query) and a notebook time range (MCP doc, "Newer consoles"). The report keeps
the dropdown value-list query and the picker types so a later pass can
upgrade the variables.

## Data sources, polling and streaming

Data source schema from `kx-query/reference/schema.md`. Refresh values from
the apply schema (`true`, `false`, or `<n>ms|s|m` from 50ms to 60m) and MCP
doc, "Refresh Per Cell".

| KX `_dataType` / `_subscriptionType` | Notebook | Fidelity |
|---|---|---|
| `query` (q or SQL `_queryString`) | placeholder statement with the q in a `TODO(translate)` comment block; q verbatim in the report | direct after translation |
| `builder` | same | direct after translation |
| `analytic` (`_selectedAnalytic`, a named q function) | placeholder naming the function and its params; the function body must be ported | partial |
| `pykx` | placeholder with the Python; rewrite as SQL | partial |
| `virtual` (`_virtualQueryString`, browser JavaScript over another source) | placeholder with the JS; fold the transform into the upstream SQL | partial |
| `static` | `auto_refresh: false` when the notebook default polls, else inherit | direct |
| `polling`, `_subscriptionInterval` seconds (`kx-query/SKILL.md`, hazard 6) | per-cell `auto_refresh: "<n>s"` (50ms..60m) | direct |
| `streaming` / `subscription` (pushed by kdb+) | per-cell `auto_refresh: "1s"` **(inferred**: notebooks poll; no push) | partial |
| `_hasUpdateQuery` incremental delta query | dropped; each refresh re-runs the full query | none |
| Several sources in one widget | the fastest interval wins for the cell | direct |
| Notebook default | the most common cell interval (ties: the faster); cells on it inherit, so `auto_refresh` is null there; MCP doc: nothing polls until a refresh value is set | direct |

The placeholder statement is `SELECT 'TODO(translate): <source>' AS todo`.
One placeholder per chart statement keeps `chart_config.queries` aligned with
the statement count. In the cell's copy of the q, `;` is written as the
full-width `；` so the console never splits a statement inside a comment;
the report and `report.json` hold the exact text.

## Gaps and fallbacks

| KX feature | Source | Fallback in the notebook |
|---|---|---|
| Heatmap `5` (a treemap) | `kx-heatmap/reference/component-schema.md` | run-mode table of the source; a sorted bar chart is a close manual alternative |
| Gauge `11178` (and Bullet) | `kx-gauge/reference/component-schema.md` | one-row table with a `between` gradient over the gauge `Min`..`Max` on `DataColumn` |
| Radar `1008` | `kx-radar/reference/component-schema.md` | table; bar chart with the radar axis column on x by hand |
| Sankey `134`, Sunburst `1134`, Contour `135`, CompareChart `43`, ChartVega `100` | `kx-specialist/reference/component-schemas.md` | table |
| Chart3D `20` | `kx-chart3d/reference/component-schema.md` | table, or 2D charts by hand |
| GeoMap `46`, OfflineMap `1035`, QuadMap `1036` | `kx-maps/SKILL.md`, `kx-offline-map/...`, `kx-quad-map/...` | table of coordinates |
| Graph `11110` / `200`, TreeView `2002` | `kx-specialist/reference/component-schemas.md` | table of edges or nodes |
| Trade `1013` (level 2 book on its own connection) | same | note cell; rebuild as a `stepArea` depth chart with a numeric x (FX example) |
| EditableList `668`, ActionTracker `1001` | same | read-only table |
| Bitmap `1999` (EmbedPy image) | same | note cell |
| Dataform `27`, FormBuilder `1014`, Datagrid edit mode (write-back) | `kx-dataform/...`, `kx-formbuilder/...` | note cell; notebooks never auto-run DDL/DML (apply schema), so the submit q becomes an INSERT the user runs, or moves to QWP ingestion |
| DataFilter `48`, QueryBuilder `10254` | `kx-datafilter/SKILL.md` | note cell; filter with variables |
| Button `25`, NavigationMenu `35`, Breadcrumbs `19` | `kx-button/...`, `kx-breadcrumbs/SKILL.md` | note cell |
| TextToSpeech `36` | `kx-texttospeech/SKILL.md` | note cell |
| Actions `map`, `nav`, `query`, `url` | `kx-actions/SKILL.md` | listed per widget: set the variable by hand, open the other tab, rely on refresh, put the link in markdown |
| Selection or focus written to a ViewState (grid, pie, heatmap) | component schemas | none; set the variable by hand |
| Notifications (`notifications.Notifications.triggers`) | `kx-dashboard-core/SKILL.md`, "Notifications" | none; a run-mode table of the trigger source with a `newRow` rule, or alerting outside the console |
| Streaming subscriptions | `kx-query/reference/schema.md` | 1s polling |
| Analytic data sources | `kx-query/reference/schema.md` | port the q function |
| Popups, themes, CSS | `kx-dashboard-core/SKILL.md` | none |

Data-bound gaps become a run-mode table cell named `[<Component>] <title>`
whose SQL starts with a `-- GAP:` line, so the data is still visible.
Widgets without data become a markdown note cell. Every gap is in the
report's gap table.

## Pending: notebook dashboards (questdb/ui PR #635)

**Not used by `convert.py` yet.** questdb/ui pull request 635 ("feat:
notebook dashboards", a draft) adds chart types, components, custom ECharts
options, column formats and click interactions to notebooks. Everything
below was read from the PR's tool definitions
(`src/consts/shared-definitions.json` at commit `dc223d4`, cited as **PR
schema**); nothing was run against a console with the PR. The converter keeps
targeting the released format until the PR merges, then gains these
mappings behind a target switch, and its `--check` moves to the merged
schema. Field names may change before the merge: recheck this section then.

### What the PR adds to `apply_notebook_state`

| Field (per cell unless noted) | Meaning (PR schema) |
|---|---|
| `chart_config.queries[].type`: `heatmap`, `band`, `rangeBar`, `boxplot`, `events` | new presets, with `heatmap {y, value}`, `band {lower, upper}`, `range {start, end}`, `box {min, q1, median, q3, max}`, `events {time, end, label, tone}` |
| `chart_config.queries[]`: `percent_stack`, `pie_shape` (`pie`, `donut`, `halfDonut`), `scatter {size, color}` | per-type options |
| `chart_config.horizontal`, `chart_config.thresholds` (`off`, `lines`, `bands`) | horizontal bars; threshold lines or bands from column formats |
| `chart_config.visual {type, columns, min, max, sparkline_query, animate_digits, buckets, severity}` | a component instead of a chart: `stat`, `gauge`, `bullet`, `orderBook`, `stateTimeline`, `uptime`, `treemap`, `sunburst`, `graph`, `sankey`, `chord`, `map`, `liquidityHeatmap`, `volumeProfile`, `footprint`, `planTree`; `columns` maps roles (`value`, `label`, `change`, `target`, `from`, `to`, `lat`, `lon`, `region`, `price`, `size`, `path`, ...) to column names, null = default by position |
| `chart_config.custom_option_json` | an ECharts option as JSON; rows bound by dataset id `q0`, `q1`... or `$rows` placeholders; no functions, colours as tones (`$positive`...); built-in custom series `barRange`, `areaRange`, `lineRange`, `stage`, `violin`, `contour`, `segmentedDoughnut`, `footprint`; maps: `world` only |
| `formats[] {column, kind, decimals, compact, prefix, suffix, thresholds, base_tone, sign_tone, visual}` | one number format per column for grid, charts and components; `kind` `number`, `percent` (a fraction), `price`, `bytes`, `duration` (ms), `text`; grid in-cell `bar`, `meter`, `sparkline` |
| `interactions {click {variable, column}, brush {from_variable, to_variable}}` | a click sets a variable from the clicked item; a drag on a time chart sets two |
| `grid_mode` (`default`, `stable`, `stream`) | `stable` keeps rows in place across refreshes; `stream` flashes new rows |
| top level `chart_sync {crosshair, zoom}` | linked crosshair and zoom across time charts |

`get_cell` gains a `render_report` (drawn or not, missing columns) and
`get_cell_image` returns a picture of a draw cell. The dashboards skill
should check both for every converted cell after applying a notebook.

### KX features the PR would map

| KX | KX fields (source) | Target with the PR | Fidelity |
|---|---|---|---|
| Heatmap `5` (a treemap) | `Data[] {Column, Size, Color}`, `GroupBy.GroupByColumns`, `SelectedAttr` + `Selected` (`kx-heatmap/reference/component-schema.md`) | `visual treemap`: `path = [GroupByColumns, Column]` (or `[Column]`), `value = Size`, `change = Color`; `interactions.click {variable: Selected, column: SelectedAttr}` | direct; colour palette replaced by the red-to-green change scale |
| Gauge `11178` | `ChartType {DataColumn, Min, Max}`, `Format {Format, Precision, Prefix, Suffix}`, `HighlightRules` (`kx-gauge/reference/component-schema.md`) | `visual gauge`: `value = DataColumn`, `min`, `max`; `formats` from `Format`; highlight rule values become `thresholds` **(inferred)** | direct |
| Bullet (in `kx-gauge`) | `ChartType {ProgressData, Target, AxisData}` | `visual bullet`: `value = ProgressData`, `target = Target`, `label = AxisData` | direct |
| Text `17` KPI tile (`Data` + `Template`) | `kx-text/SKILL.md`, "Single-value stat / KPI tile" | `visual stat` on the first row: value, label; the template's other text in `caption` **(inferred)** | partial |
| Radar `1008` | `DataSet {Radar, Layers[] {Data}}` (`kx-radar/reference/component-schema.md`) | `custom_option_json` radar: indicators from the `Radar` axis column, one series per layer column via `$rows` (`items`, `column`); ECharts needs a max per indicator, computed in SQL **(inferred)** | partial |
| Sankey `134` | `Data`, `AggregateColumn` (`kx-specialist`, visualization-only table) | `visual sankey`: `value = AggregateColumn`; `from`, `to` = the first two text columns **(inferred**: KX documents no source/target fields) | partial |
| Sunburst `1134` | `Data`, `NodeClick`, `Selected` | `visual sunburst`: `path` = text columns in order, `value` = first numeric (PR defaults) **(inferred)**; `Selected` becomes a click interaction | partial |
| Graph `11110` / `200` | `Data {Nodes, Edges}`, edges `from`, `to`; `Basic.Selected` (`kx-specialist`, "GRAPH") | `visual graph` on the Edges source: `from`, `to`, `value` (`count()` per pair in SQL when there is none); node labels from the Nodes source are dropped (nodes are named by id); `Selected` becomes a click interaction | partial |
| TreeView `2002` | `NodeId`, `NodeParent`, `NodeText` (`kx-specialist`, "TREEVIEW") | `custom_option_json` tree series with a `$rows` `tree` shape, which needs one path column per level: id/parent pairs need one self-join per level in SQL (no recursive queries) | partial, fixed depth only |
| Contour `135` | `Data`, `Type` | `custom_option_json` with the built-in `contour` custom series; its fields are not in the PR's tool description, so this is filled by hand | partial |
| ChartVega `100` | `Config` (a Vega-lite spec) | `custom_option_json` written from the spec by the agent; Vega-lite transforms move into SQL | partial, by hand |
| GeoMap `46`, OfflineMap `1035`, QuadMap `1036` | `Points` (lat/lng), `OverLay` (GeoJSON choropleth), `Heatmap`, `Lines`, `Circles`, `Voronoi` (`kx-maps/SKILL.md`) | `Points`: `visual map` with `lat`, `lon`, `value`, `label`; `OverLay` with country regions: `visual map` with `region`, `value` (Natural Earth names); `Lines`: custom chart `lines` series on `geo`. World map only: no street tiles, satellite view or custom GeoJSON | partial |
| Trade `1013` (level 2 book) | `Connection`, `Symbols`, `Cells`, `PriceLevel` (`kx-specialist`, "TRADE") | `visual orderBook`: statement 0 asks (best first), statement 1 bids (best first), price and size; Trade reads kdb+ directly rather than a data source, so both statements are TODO placeholders for the translator; colours dropped | partial |
| Datagrid `Format`/`Precision`, `Prefix`/`Suffix` per column | `kx-datagrid/reference/component-schema.md` | `formats` `{kind: number or price, decimals, prefix, suffix}` | direct |
| Datagrid `HighlightChanges` / `ShowArrowsOnChange` | same | the existing `previous` rules plus `grid_mode: stable` | direct |
| Datagrid `Selection.SelectedValue`, `RowSelectionColumn` | same | `interactions.click {variable, column: RowSelectionColumn}` | direct |
| Pie donut hole | `kx-pie/reference/component-schema.md` | `pie_shape: donut` | direct |
| ChartGL `Bar` with `BarOrientation: Horizontal` | `kx-chartgl/reference/component-schema.md` | `horizontal: true` | direct |
| ChartGL `Bubble` | same | `scatter {size}` from the radius column | direct |
| ChartGL `Bounds` | same | `band {lower, upper}` **(inferred**: the layer's two bound columns) | partial |
| ChartGL `Heatmap` layer | same | `heatmap {y, value}`, x = the chart's x column | partial |
| ChartGL `Annotations`, `Overlay` | same | `events {time, end, label}` from a query; static annotations become a constant SELECT | partial |
| Actions `query`, `map` that set a ViewState; selections written to a ViewState | `kx-actions/SKILL.md`, component schemas | `interactions.click` setting the variable (declared in `variables` with its default) | direct |
| Streaming tape-like grids | `kx-query/reference/schema.md` | polling as before, plus `grid_mode: stream` to flash new rows | partial: still polling |

### Still gaps with the PR

Chart3D; CompareChart; write-back (Dataform, FormBuilder, grid edit mode,
EditableList, ActionTracker); Button, NavigationMenu, Breadcrumbs,
DataFilter, QueryBuilder; Actions `nav` and `url`; notifications; popups;
themes and CSS; TextToSpeech; Bitmap; street maps and custom GeoJSON;
push streaming. ECharts custom charts cannot run JavaScript, so KX
formatters or tooltips written as code are dropped.

## Notebook format notes

- `apply_notebook_state` (snake_case, apply schema): top-level `buffer_id`,
  `layout_mode`, `auto_refresh_default`, `maximized_cell_id`, `variables`,
  `cells`; every cell carries all of `id`, `name`, `value`, `preserve_value`,
  `type`, `mode`, `auto_refresh`, `editor_height`, `result_height`, `view`,
  `chart_config`, `grid`, `highlight_config`. New cells have `id: null`.
  `buffer_id` comes from `create_notebook` and is left `null` in the files.
- Console export (camelCase, examples): Dexie envelope
  `formatName: "dexie"`, table `buffers`, one row per tab with `label`,
  `value`, `position`, `id`, `notebookViewState {cells, focusedCellId,
  maximizedCellId, settings {layoutMode, layout[{i,x,y,w,h}], variables,
  autoRefreshDefault}}` and a `$types` map. Cells use `chartConfig`
  (`xColumn`, `queries[{type, yColumns, ohlc, axis, name,
  partitionByColumn}]`, `rightAxis`), `autoRefresh`, `paneView`,
  `topHeight`, `bottomHeight`.
- `convert.py --check` validates the apply payloads against the apply schema
  (keys, enums, ranges, statement count per chart) and the export against
  the key paths and value types of the two examples.
