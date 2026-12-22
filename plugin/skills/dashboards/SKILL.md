---
name: dashboards
description: Convert KX Dashboards JSON into QuestDB Web Console notebooks - layout, charts, tables, variables and refresh mechanically, q data sources translated by the q-translator agent - and apply them to a paired console. Part of a kdb+ to QuestDB migration.
argument-hint: "<dashboard.json> [migration dir]"
---

# KX Dashboards to Web Console notebooks

Questions to the user: only those in `../migrate/QUESTIONS.md`, each
started with its ID and wording there ("C4. Where does the list of
q queries come from?"), and only when you cannot work out the answer.

Layout, charts, tables, variables and refresh rates convert mechanically
with a script. q data sources do not: each is left as a
`SELECT 'TODO(translate): <source>' AS todo` placeholder, translated by the
q-translator agent, filled back in and run. `MAPPING.md` next to this file
lists every KX component and how it maps, with fidelity and source.

## 1. Convert

First check the target console: `kdbmig run qsql "SELECT build()"`. QuestDB
10.3 and later (`--console 10.3`, the default) draws panels: KX gauges,
bullets, treemaps (KX Heatmap), sankeys, sunbursts, graphs and point maps
become panels, radars and tree views a custom ECharts chart, a single-value
KPI text a stat tile; grid number formats carry over, and KX selections and click actions
become click to filter. On 10.2, pass `--console 10.2`: those components
fall back to tables.

```
kdbmig run convert_dashboard <dashboard.json> -o dashboards --check
```

Outputs, named after the input: `<stem>.<n>-<screen>.apply.json` (arguments
for the QuestDB MCP tool `apply_notebook_state`, one per screen),
`<stem>.export.json` (console import file), `<stem>.report.md` (every widget
and data source with its verbatim q, parameters and the gaps). `--check`
validates against the target console's tool schema (and against the
`questdb` skill's example notebooks when that skill is installed). Read the
report and tell the user the gaps: components still without a notebook
equivalent (3D charts, the Trade widget, write-back forms,
buttons and navigation) fall back to tables or notes; other actions,
notifications and popups are listed only; streaming becomes 1 second
polling. Each panel cell's header lists the columns the translation must
return (a sankey's flow ends, a map's lat and lon). A tree view's
translation turns KX's id/parent rows into a constant `root` column,
`level1`, `level2`, ... (the node text at each depth, one self-join per
level, as deep as the hierarchy goes) and `size` (1 per row); ask the user
the hierarchy's depth if the data does not show it. Branches shorter than
the deepest end in a `(null)` leaf, so tell the user when depths differ.

## 2. Translate the data sources

Add each data source to the migration's `queries.jsonl` with an id like
`dash_<source>`. Notebook variables become `@Name` in SQL (the cell headers
list them, for example `@Filters_sym`); tell the translator so it uses
`@Filters_sym` instead of a `{param}`. Run the q-translator agent on those
ids (the translate skill). Dashboard queries usually have no kdb+ reference
output: validation is that each query runs and returns the columns the
chart config names. If the customer can save kdb+ outputs for them with
fixed variable values, add references and validate them like any query.

Then build a map `{source name: sql}` from the translations and fill it in:

```
kdbmig run fill_translations map.json dashboards/<stem>.*.apply.json --set "Filters_sym='ABC'"
```

KX defaults often name a date or symbol QuestDB has no rows for (an old
demo date): pick values with data and pass them with `--set`; they become
the notebook's defaults, in its variables, its Parameters note and the
import file. Never edit the payloads by hand for this.

It replaces each placeholder, runs every read query with a DECLARE block of
the notebook variables, and writes `*.translated.apply.json`, and the
filled console import file `<stem>.translated.export.json` (the untranslated
`<stem>.export.json` has placeholder cells: never hand that one over). It
also points highlight rules, column formats, the click binding and panel
roles at the columns each query returns: through the SQL's alias
(`ex AS "Exch"`) or a match that differs only in case, printed as `columns
renamed to the query's`; a column the query does not return is an error to
fix in the translation. Keep one statement per chart query; chart columns
must match the column names in the cell header or the chart_config must
change.

## 3. Apply

Before pairing, check which console the QuestDB MCP server opens: it
pairs with `CONSOLE_ORIGIN` from its own configuration, not with
`kdbmig.json`'s host. Ask the user to run `! claude mcp get questdb` (the
`!` puts its output here) and compare the origin with the migration's
QuestDB (`http://<kdbmig.json host>`).

- Same origin: pair (the MCP's own pairing steps).
- Different origin, or no QuestDB MCP server: do not pair with the other
  console. Give the user these steps, with the real values filled in. A
  `local`-scope server of the same name is used only in this folder and
  takes precedence over a user-scope one, so their other projects keep
  theirs:
  1. `/exit`
  2. In this same folder (local scope is tied to it):
     `claude mcp add --scope local questdb -e CONSOLE_ORIGIN=http://<host> -- <command and args of their existing server, from claude mcp get>`
     (with none: `npx -y @questdb/mcp-server-questdb@0.6.0`, the version
     for the 10.3 and later console; the console's MCP status pill shows the
     version it expects). Write the
     whole command with every value filled in, ready to paste: the
     command after `--` is required, and a placeholder left in it fails.
  3. `claude --continue`, then open `http://<host>` in the browser.
  Then check again with `claude mcp get questdb`, and pair.
- Or, without pairing: import the export file from the console's tab menu
  (`<stem>.export.json`).

With the QuestDB MCP paired to the console: `create_notebook`, then
`apply_notebook_state` with each translated payload. Or import the export
file from the console's tab menu (it carries panels, formats and click
bindings, but not highlight rules: apply the payloads when the grids have
them). Imported tables run the first time their tab is opened. The console
skips a tab whose label and content match one it already has, open or
closed: rename the tab in the console, or delete the old one, before
importing the same file again. A 10.3 payload needs an MCP server that has `set_cell_visual` in its
tool list (0.6.0); an older one rejects the panel fields, so convert with
`--console 10.2` or update the server. After applying, open the notebook
and read each draw cell's `render_report` with `get_cell` (or look at it
with `get_cell_image`): a panel naming a column the query does not return
says so there. If the console is opened from a remote
host, pair through an SSH tunnel to `localhost` (Chrome blocks a public
page from reaching the MCP bridge on 127.0.0.1).

Credits: KX Dashboards field names and semantics come from the KX
Dashboards skills in KxSystems/kx-skills (Apache 2.0, copyright KX). No KX
code is included.
