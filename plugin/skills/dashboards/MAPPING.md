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

- for the 10.3 and later console, the `apply_notebook_state`, `set_cell_visual`,
  `set_cell_custom_chart`, `set_cell_formats` and `set_cell_interactions`
  definitions in questdb/ui `src/consts/shared-definitions.json` (merged with
  pull request #635, "notebook dashboards", on 2026-12-10; cited as
  **console schema**), and for the import file the types in
  `src/store/notebook.ts`, `CellChart/chartTypes.ts` and
  `utils/formats/columnFormat.ts` (cited as **console types**)

`convert_dashboard.py` targets the 10.3 console (also 10.4) by default, and
the 10.2 console with `--console 10.2`, where every row below marked
**10.3** falls back to the 10.2 mapping (tables, notes, dropped fields).
Rendering on 10.4.0 was checked with `tests/dashboards/panels.kx.json`,
applied through the QuestDB MCP server 0.6.0 and imported as a file: every
panel, custom chart and table drew, and the render reports were read back.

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
| PieJS `1009` | `kx-pie/reference/component-schema.md` | `sql`, `draw` | `pie`: `x_column = DataSet.Label`, `y_columns = [Layers[0].Segment]`; **10.3**: `DonutRatio` > 0 gives `pie_shape: donut`, `Selected` or `Focus` a click on a slice setting that variable from the label column | | direct (extra rings dropped) |
| Datagrid `21` | `kx-datagrid/reference/component-schema.md` | `sql`, mode `run`, `highlight_config` | | | direct |
| Datatable (pivot grid) `3` | `kx-query/reference/pivot-grid.md` | `sql`, `run`; the pivot moves into the translated SQL (`PIVOT`) | | | partial |
| Text `17` (static `HtmlText`) | `kx-text/SKILL.md` | `markdown` (HTML converted to markdown) | | | direct |
| Text `17` with `Data` + `Template` (KPI tile) | `kx-text/SKILL.md`, "Single-value stat / KPI tile" | **10.3**, template naming one column (`{{this.0.col}}`): `draw`, `stat` panel with `value = col`; the template's other text is dropped (a stat caption comes from a column). Several columns, or 10.2: `run` table of the first row; template kept in the report | | | partial |
| Text `17` with a ViewState-only `Template` | `kx-text/SKILL.md`, "ViewState interpolation" | `markdown` naming `@variable` (markdown does not interpolate) | | | partial |
| Dropdown `16` | `kx-dropdown/reference/component-schema.md` | entry in a "Parameters" markdown cell | | plain variable from `SelectedValue`; value list query reported for typed `list` variables on newer consoles (MCP doc, "Newer consoles") | partial |
| DatePicker `15` | `kx-datepicker/reference/component-schema.md` | Parameters cell | | variable from `SelectedDate`; the notebook time range (`@timeFilter`) on newer consoles is the better target | partial |
| TextInput `33` | `kx-textinput/SKILL.md` | Parameters cell | | variable from `Basics.Text` (a `text` variable on newer consoles) | direct |
| SelectionControls `34` | `kx-selectioncontrols/SKILL.md` | Parameters cell | | variable from `SelectedValue` | partial |
| PlayBack `47` | `kx-playback/SKILL.md` | Parameters cell | | variable from `Selected`; replay by editing it, like `@asof` in the FX example (MCP doc) | partial |
| Tabs `26`, Accordion `56` | `kx-tabs/reference/component-schema.md`, `kx-accordion/reference/component-schema.md` | flattened: one `## <tab>` markdown cell per tab, children below it | | | partial |
| Panel `50`, FlexPanel `1011`, OverlayPanel `57` | `kx-dashboard-core/SKILL.md` "Widget Wrapper", `kx-flex-panel/SKILL.md` | flattened into the container's rectangle; children assumed on a 36x24 grid inside it, FlexPanel children flowed left to right **(inferred)** | | | partial |
| Gauge `11178`, Heatmap `5`, Radar `1008`, Sankey `134`, Sunburst `1134`, Graph `11110`, OfflineMap `1035`, QuadMap `1036`, TreeView `2002` | see "Panels and custom charts (10.3 console)" | **10.3**: panel or custom chart; 10.2: fallback cell (see Gaps) | | | direct or partial; none on 10.2 |
| the other gap components | see Gaps | fallback cell | | | none |

### ChartGL layers

Layer fields from `kx-chartgl/reference/component-schema.md`, "Layers".
Notebook chart types from MCP doc, "Charts", and the apply schema enum.

| KX `_Type` | Condition | Notebook query `type` | Notes |
|---|---|---|---|
| `Line` | `Line.Interpolation.Interpolation` = `Linear` or `Monotone`, `Fill` = `No Fill` | `line` | Monotone drawn straight; `LineStyle` dashes dropped |
| `Line` | `Fill` = `Solid`, `Gradient`, `Above` or `Below` | `area` | |
| `Line` | `Interpolation` = `Stepped` | `stepLine`, or `stepArea` when filled | |
| `Bar` | | `bar` | `BarOrientation: Horizontal`: **10.3** `horizontal: true` when every series of the chart is a bar; otherwise drawn vertical |
| `Bar` | any axis with `Stacked: true` | `stackedBar` | single-query only (MCP doc); downgraded to `bar` when the cell has several statements |
| `Waterfall` | | `bar` | running totals must move into SQL |
| `Bubble` | | `scatter` | `Bubbles.RadiusData` column: **10.3** `scatter {size}`; 10.2 dropped. Single-query only, downgraded to `line` in multi-statement cells |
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
| Left axis `Title.LabelString`, `Range.UseMinMax` + `Min`/`Max` | **10.3** `left_axis {name, min, max}`; 10.2 dropped (its apply schema has `right_axis` only) | direct on 10.3 |
| `Logarithmic` axis type | drawn linear | none |
| `YAxis: "*"` or a pattern like `ema*` (`kx-chartgl/reference/examples.md`, Example 4) | expanded against the data source `_columns`; else `y_columns: null` (all numeric) | direct |
| `ColorData` column | `partition_by_column` **(inferred**: KX documents ColorData as colour by column) | partial |
| `Name` | query `name`; `Basics.Name` becomes the cell name (chart title) | direct |
| `OverrideRules`, layer `HighlightRules`, `Overlay`, `Annotations`, `Legend`, `FileExport` | dropped, reported | none |
| Layer `Actions`: the first `map` action on `Click` (`Current` column into a `Target` ViewState, `kx-actions/SKILL.md`) | **10.3** `interactions.click {variable, column: Current}` (click to filter); other actions are gaps | direct on 10.3 |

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
| Column `Format` `Number`, `Formatted Number`, `Smart Number`, `Percentage` with `Precision`, `Prefix`, `Suffix` | **10.3** `formats {column, kind: number or percent, decimals, compact for Smart Number, prefix, suffix}` (console schema); `Percentage` assumes the values are fractions **(inferred)**; dates, times and 10.2: listed as SQL work | direct on 10.3 |
| `DisplayName`, `Hidden`, `Footer`, `SortColumn`/`SortOrder`, grouping | listed in the report as SQL work (aliases, column list, `ORDER BY`, `GROUP BY`) | partial |
| `Selection.SelectedValue` with `SelectedField` (or `RowSelectionColumn`); a `map` action in `Selection.Actions` | **10.3** `interactions.click {variable, column}`: a click on a row sets the variable | direct on 10.3 |
| `EditMode`, other `Selection.Actions` | gaps | none |

`fill_translations` points formats, the click column and panel roles at the
columns the translated query returns, as it does for highlight rules (the
SQL alias, or a match that differs only in case).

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

## Panels and custom charts (10.3 console)

The 10.3 console draws a draw-mode cell as a preset chart, a panel
(`chart_config.visual`: 16 types, each mapping roles such as `value`,
`label`, `path`, `from`, `to`, `lat` to result columns) or a custom ECharts
option (`chart_config.custom_option_json`, rows bound by placeholders, no
JavaScript), with `queries: []` (console schema). Every panel reads the
first statement of its cell; its header lists the columns the translation
must return. Colours become the nearest console hue **(inferred**, as for
highlight rules).

| KX | KX fields (source) | Notebook | Fidelity |
|---|---|---|---|
| Gauge `11178`, `ChartType._Type: Gauge` | `DataColumn`, `Min`, `Max`, `Color`, `HighlightRules {RuleColor, RuleOperation, RuleValue}`, `Format {Format, Precision, Prefix, Suffix}` (`kx-gauge/reference/component-schema.md`) | `gauge` panel: `value = DataColumn`, `min`, `max`, `base_color` from `Color`; the format of `DataColumn` from `Format`; highlight rules become format thresholds: KX colours a value below a rule's value with that rule's colour, the console gives a value at or above a threshold its tone, so the first rule's colour is the base tone, each next rule's colour starts at the previous rule's value, and `Color` starts at the last one. A `<=` rule's boundary value takes the next band. KX hides the rule colours while `ShowProgress` is on; the panel shows them | direct |
| Gauge `11178`, `ChartType._Type: Bullet` | `ProgressData`, `Target`, `AxisData`, `ProgressColor`, `Min`, `Max`, `Transposed` (same) | `bullet` panel: `label = AxisData`, `value = ProgressData`, `target = Target`, `min`, `max`, `base_color` from `ProgressColor`; vertical bullets drawn horizontal; background bands not carried | direct |
| Heatmap `5` (a treemap) | `Data[0] {Column, Size, Color}`, `GroupBy {UseGroupBy, GroupByColumns}`, `ColorPalette.ColorType`, `Basics.Selected` + `SelectedAttr`, `Actions` (`kx-heatmap/reference/component-schema.md`) | `treemap` panel: `path = [GroupByColumns, Column]` (or `[Column]`), `value = Size`; for `Scaled`, `Gradient` or `Gradient Percentage` colouring, `change = Color` with a sign-coloured format on it (green up, red down) **(inferred)**; `Selected` becomes a click on a tile setting that variable from `SelectedAttr`; extra layers, custom labels and palettes dropped | direct |
| Radar `1008` | `DataSet.Radar` (axis column), `DataSet.Layers[].Data` and `Display` (`kx-radar/reference/component-schema.md`) | custom ECharts radar: one indicator per row of the axis column (`$rows` shape `items`), one series per layer column (`$rows` shape `column`), named by `Display`; indicator ranges are automatic; layers bound to a ViewState dropped | partial |
| Sankey `134` | `Data`, `AggregateColumn` (`kx-specialist/reference/component-schemas.md`, "Visualization-Only Reference") | `sankey` panel: `value = AggregateColumn`; `from`, `to` = the first two other columns of the data source **(inferred**: KX documents no source or target fields), else columns `source` and `target` the translation must return | partial |
| Sunburst `1134` | `Data`, `Selected` (same) | `sunburst` panel: `path` = the data source columns but the last, `value` = the last **(inferred)**; `Selected` becomes a click setting that variable from the outermost ring's column **(inferred)** | partial |
| Graph `11110` / `200` | `Data.Edges` (`from`, `to`), `Data.Nodes`, `Basic.Selected` (`kx-specialist/reference/component-schemas.md`, "GRAPH") | `graph` panel on the Edges source: `from`, `to`, and `value = weight`, which the translation returns (1 per edge, or a count); node labels from the Nodes source are not drawn (nodes are named by id); node and edge selections are gaps (a node is drawn from rows that disagree on any one column) | partial |
| OfflineMap `1035` | `Points[]` and `Circles[]` with `DataSource`, `ID`, `Latitude`, `Longitude`, `Label` + `UseLabel`, `IconScale` or `Radius`, `Actions` (`kx-offline-map/reference/map-blocks.md`) | `map` panel, `map_mode: points`: `lat`, `lon`, `label` (`Label` when shown, else `ID`), `value` (`Radius` for circles, `IconScale` for points); the first layer with lat/lng columns only; a `map` action on click becomes click to filter; lines, heatmaps, GeoJSON and other layers dropped; world map only, no tiles | partial |
| TreeView `2002` | `NodeId`, `NodeParent`, `NodeText`, `Selected`, `Opened` (`kx-specialist/reference/component-schemas.md`, "TREEVIEW") | custom ECharts tree (`$rows` shape `tree`), laid out left to right, two levels open, a click expands a node. The console builds the nesting from one column per level, and SQL has no recursive queries, so the translation turns the id/parent rows into a constant column `root` (the top node), `level1`, `level2`, ... holding `NodeText` at each depth (one self-join per level: the depth must be known; three assumed, and `fill_translations` follows the level columns the query returns), and `size`, 1 per row (the tree needs a value; a node's tooltip then counts the rows under it). A branch shorter than the deepest one ends in a `(null)` leaf. Node selection, opened nodes, checkboxes and the node template are not carried | partial |
| QuadMap `1036` | `Points[]` with `Coordinates: lat/lng`, `DataSource`, `Latitude`, `Longitude` (`kx-quad-map/reference/component-schema.md`) | as OfflineMap; `x/y` layers are not mapped | partial |
| Text `17` KPI, Datagrid formats and selections, Pie donut and selection, ChartGL horizontal bars, bubbles, left axis, click actions | see the component, ChartGL and Datagrid tables above | | |

Click to filter (`interactions.click {variable, column}`, console schema)
replaces a KX `map` action on `Click` and a selection written to a
ViewState, for one binding per cell. A click sets the variable to the
clicked row's value of that column, and every cell using the variable
refreshes. The console has no drag-to-filter: a drag on a time chart zooms
it (and, with `chart_sync.zoom`, the other time charts) without setting a
variable, so a KX range selection stays a gap.

## Gaps and fallbacks

| KX feature | Source | Fallback in the notebook |
|---|---|---|
| Heatmap `5`, Gauge `11178`, Radar `1008`, Sankey `134`, Sunburst `1134`, Graph `11110`, OfflineMap `1035`, QuadMap `1036`, TreeView `2002` on the 10.2 console | as above | run-mode table of the source; the gauge as a one-row table with a `between` gradient over `Min`..`Max` on `DataColumn` |
| Contour `135`, CompareChart `43`, ChartVega `100` | `kx-specialist/reference/component-schemas.md` | table; on 10.3 a custom ECharts option can be written by hand (the console's built-in `contour` series for Contour, the Vega-lite spec rewritten for ChartVega) |
| Chart3D `20` | `kx-chart3d/reference/component-schema.md` | table, or 2D charts by hand |
| GeoMap `46` | `kx-maps/SKILL.md` (its point layers are not documented) | table; a `map` panel by hand on 10.3 |
| TreeView `2002` on the 10.2 console | `kx-specialist/reference/component-schemas.md` | table of nodes |
| Trade `1013` (level 2 book on its own connection) | same | note cell; rebuild as an `orderBook` panel (10.3: `price`, `size` and a side column from one query) or a `stepArea` depth chart with a numeric x (FX example) |
| EditableList `668`, ActionTracker `1001` | same | read-only table |
| Bitmap `1999` (EmbedPy image) | same | note cell |
| Dataform `27`, FormBuilder `1014`, Datagrid edit mode (write-back) | `kx-dataform/...`, `kx-formbuilder/...` | note cell; notebooks never auto-run DDL/DML (apply schema), so the submit q becomes an INSERT the user runs, or moves to QWP ingestion |
| DataFilter `48`, QueryBuilder `10254` | `kx-datafilter/SKILL.md` | note cell; filter with variables |
| Button `25`, NavigationMenu `35`, Breadcrumbs `19` | `kx-button/...`, `kx-breadcrumbs/SKILL.md` | note cell |
| TextToSpeech `36` | `kx-texttospeech/SKILL.md` | note cell |
| Actions `nav`, `query`, `url`; `map` actions on hover or double click; a second click binding in one widget | `kx-actions/SKILL.md` | listed per widget: open the other tab, rely on refresh, put the link in markdown, set the variable by hand |
| Selection or focus written to a ViewState on 10.2; Graph and TreeView selections; range selections | component schemas | none; set the variable by hand |
| Notifications (`notifications.Notifications.triggers`) | `kx-dashboard-core/SKILL.md`, "Notifications" | none; a run-mode table of the trigger source with a `newRow` rule, or alerting outside the console |
| Streaming subscriptions | `kx-query/reference/schema.md` | 1s polling |
| Analytic data sources | `kx-query/reference/schema.md` | port the q function |
| Popups, themes, CSS; JavaScript formatters and tooltips | `kx-dashboard-core/SKILL.md` | none (custom ECharts options take templates, not functions) |

Data-bound gaps become a run-mode table cell named `[<Component>] <title>`
whose SQL starts with a `-- GAP:` line, so the data is still visible.
Widgets without data become a markdown note cell. Every gap is in the
report's gap table.

## Notebook format notes

- `apply_notebook_state` (snake_case, apply schema): top-level `buffer_id`,
  `layout_mode`, `auto_refresh_default`, `maximized_cell_id`, `variables`,
  `cells`; every cell carries all of `id`, `name`, `value`, `preserve_value`,
  `type`, `mode`, `auto_refresh`, `editor_height`, `result_height`, `view`,
  `chart_config`, `grid`, `highlight_config`. New cells have `id: null`.
  `buffer_id` comes from `create_notebook` and is left `null` in the files.
- The 10.3 console schema requires every key and accepts no others: top-level
  `notebook_mode` and `chart_sync` too (both `null`: keep the console's);
  per cell `formats` and `interactions`; `chart_config` also takes `visual`,
  `custom_option_json`, `horizontal`, `scatter_color_scales`, `references`,
  `single_query` (and optionally `left_axis`); each query also takes
  `heatmap`, `color_scale`, `series_colors`, `category_colors`,
  `role_colors`, `band`, `range`, `box`, `percent_stack`, `pie_shape`,
  `scatter`. A panel or custom chart cell has `queries: []`.
- Console export (camelCase, examples): Dexie envelope
  `formatName: "dexie"`, table `buffers`, one row per tab with `label`,
  `value`, `position`, `id`, `notebookViewState {cells, focusedCellId,
  maximizedCellId, settings {layoutMode, layout[{i,x,y,w,h}], variables,
  autoRefreshDefault}}` and a `$types` map. Cells use `chartConfig`
  (`xColumn`, `queries[{type, yColumns, ohlc, axis, name,
  partitionByColumn}]`, `rightAxis`), `autoRefresh`, `paneView`,
  `topHeight`, `bottomHeight`. On 10.3 (console types): `chartConfig` also
  `visual` (camelCase roles and options), `custom {option}` (the parsed
  ECharts object), `horizontal`, `leftAxis`, queries `pieShape` and
  `scatter`; the cell `formats` (an object keyed by column) and
  `interactions {click}`. Run-mode cells carry `lastRunStatus: "success"`:
  the console runs an imported table cell on first open only with that
  marker, and only when it is read-only (console types,
  `utils/notebooks/importRunPlan.ts`); without it the cell opens as bare
  SQL. An import is skipped when a tab with the same label and content
  exists (`Monaco/importTabs.ts`). On 10.3, highlight rules are written as
  the console stores them (`components/ResultGrid/highlight/types.ts`):
  hue names become palette tokens (`theme/chartPalette.ts`), and each rule
  gets a `target`, an `appliesTo` and a `condition`, as the console's own
  `utils/tools/highlightConfigWire.ts` converts the apply shape. The 10.2
  export leaves them out; its apply payloads carry them.
- `convert.py --check` validates the apply payloads against the target
  console's apply schema (keys, enums, ranges, statement count per chart,
  panel roles, formats, that a click names a notebook variable) and the
  export against the key paths and value types of the two examples, plus the
  10.3 fields above.
