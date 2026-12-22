#!/usr/bin/env python3
"""Convert a KX Dashboards JSON file into QuestDB Web Console notebooks.

Deterministic, standard library only. For each KX screen it writes:

  <stem>.<n>-<screen>.apply.json  the argument object for the QuestDB MCP tool
                                  apply_notebook_state (snake_case); fill in
                                  buffer_id from create_notebook before use
  <stem>.export.json              one importable Web Console file holding every
                                  screen as a notebook tab (tab bar menu >
                                  Import tabs), camelCase like the console's
                                  own exports
  <stem>.report.json / .md        every widget with its mapping and fidelity,
                                  every data source with its verbatim q, every
                                  ViewState with its notebook variable, gaps

q is never translated here. Each data source becomes a placeholder statement
preceded by a SQL comment block marked TODO(translate) that carries the q;
the kdb-to-questdb skill translates it and the harness validates it.

KX facts come from the KX Dashboards skills in vendor/kx-skills
(KxSystems/kx-skills, Apache 2.0, copyright KX); see MAPPING.md for sources.

Two targets: the Web Console of QuestDB 10.3 and later (the default), whose
notebooks have panels (gauge, treemap, map, ...), custom ECharts charts,
column formats and click to filter; and the 10.2 console (--console 10.2),
where those KX components fall back to tables.

Usage:
  convert.py INPUT.json [-o OUTDIR] [--console 10.3|10.2] [--check] [--examples DIR]
"""

import argparse
import colorsys
import fnmatch
import html
import json
import os
import re
import sys
import uuid
from collections import Counter, OrderedDict

KX_COLS = 36            # kx-dashboard-core/SKILL.md, "Widget Wrapper"
KX_ROWS = 24
NB_COLS = 12            # dashboards-mcp.md, "Rules That Bite"
DEFAULT_ROW_PX = 25     # kx-dashboard-core/SKILL.md envelope "rowHeight": 25
CHART_MIN_PX = 296      # apply_notebook_state: preset charts need >= 296px; panels and custom charts 100
TABLE_MIN_PX = 100
# Smallest table pane that shows at least one data row under the result
# toolbar and header (checked in a live console: 100px shows headers only).
TABLE_USABLE_PX = 170
MAX_PX = 2400
MARKDOWN_TITLE_PX = 86
EXPORT_TOP_PX = 72      # editor pane height used by the example exports
EXPORT_UNIT_PX = 30     # inferred: example exports use about 30px per grid h unit
STREAMING_REFRESH = "1s"  # inferred: closest notebook equivalent to push updates
NS = uuid.UUID("0c6f5d0e-9a3b-4e57-8d0a-5b1f2c7e4a91")
TODO = "TODO(translate)"
EXAMPLES_DIR = os.path.expanduser("~/.claude/skills/questdb/references/examples")

CHART_TYPES = ["line", "area", "stepLine", "stepArea", "bar", "stackedBar",
               "scatter", "pie", "candlestick"]
SINGLE_QUERY_TYPES = {"pie", "scatter", "stackedBar"}
HUES = ["red", "teal", "amber", "lime", "orange", "purple", "green", "pink", "blue", "olive"]
RESERVED_VARS = {"timefrom", "timeto", "timefilter"}
# SQL keywords the console parser trips on as names (dashboards-mcp.md), plus common ones.
SQL_WORDS = {"lt", "asof", "sample", "splice", "horizon", "window", "select", "from", "where",
             "by", "date", "time", "timestamp", "order", "group", "limit", "join", "on", "in",
             "and", "or", "not", "is", "null", "like", "between", "case", "when", "then", "else",
             "end", "as", "latest", "fill", "align", "to", "with", "union", "all", "distinct"}

# ---------------------------------------------------------------- component registry
# label -> (notebook equivalent, fidelity, KX source file). Fidelity: direct, partial, none.
SK = "vendor/kx-skills/plugins/kx-dashboards-knowledge/skills/"
REGISTRY = {
    "ChartGL":          ("sql cell, draw mode, chart per layer group", "direct", SK + "kx-chartgl/reference/component-schema.md"),
    "ChartJS":          ("sql cell, draw mode (line)", "partial", SK + "kx-specialist/reference/component-schemas.md"),
    "ChartIQ":          ("sql cell, draw mode (candlestick)", "partial", SK + "kx-specialist/reference/component-schemas.md"),
    "PieJS":            ("sql cell, draw mode, pie", "direct", SK + "kx-pie/reference/component-schema.md"),
    "Datagrid":         ("sql cell, run mode, highlight rules", "direct", SK + "kx-datagrid/reference/component-schema.md"),
    "Datatable":        ("sql cell, run mode (pivot moves into SQL PIVOT)", "partial", SK + "kx-query/reference/pivot-grid.md"),
    "Text":             ("markdown cell, or run-mode KPI cell when data bound", "direct", SK + "kx-text/SKILL.md"),
    "Dropdown":         ("notebook variable", "partial", SK + "kx-dropdown/reference/component-schema.md"),
    "DatePicker":       ("notebook variable", "partial", SK + "kx-datepicker/reference/component-schema.md"),
    "TextInput":        ("notebook variable", "direct", SK + "kx-textinput/SKILL.md"),
    "SelectionControls": ("notebook variable", "partial", SK + "kx-selectioncontrols/SKILL.md"),
    "PlayBack":         ("notebook variable (@asof replay pattern)", "partial", SK + "kx-playback/SKILL.md"),
    "Tabs":             ("flattened: markdown section cell per tab", "partial", SK + "kx-tabs/reference/component-schema.md"),
    "Panel":            ("flattened into the notebook grid", "partial", SK + "kx-basiccomponents-containers/SKILL.md"),
    "FlexPanel":        ("flattened into the notebook grid", "partial", SK + "kx-flex-panel/SKILL.md"),
    "Accordion":        ("flattened: markdown section cell per section", "partial", SK + "kx-accordion/reference/component-schema.md"),
    "OverlayPanel":     ("flattened into the notebook grid", "partial", SK + "kx-basiccomponents-containers/SKILL.md"),
    "Gauge":            ("none; run-mode table with gradient Min..Max", "none", SK + "kx-gauge/reference/component-schema.md"),
    "Heatmap":          ("none; run-mode table", "none", SK + "kx-heatmap/reference/component-schema.md"),
    "Radar":            ("none; run-mode table", "none", SK + "kx-radar/reference/component-schema.md"),
    "Sankey":           ("none; run-mode table", "none", SK + "kx-specialist/reference/component-schemas.md"),
    "Sunburst":         ("none; run-mode table", "none", SK + "kx-specialist/reference/component-schemas.md"),
    "Contour":          ("none; run-mode table", "none", SK + "kx-specialist/reference/component-schemas.md"),
    "CompareChart":     ("none; run-mode table", "none", SK + "kx-specialist/reference/component-schemas.md"),
    "ChartVega":        ("none; run-mode table", "none", SK + "kx-specialist/reference/component-schemas.md"),
    "Chart3D":          ("none; run-mode table", "none", SK + "kx-chart3d/reference/component-schema.md"),
    "GeoMap":           ("none; run-mode table", "none", SK + "kx-maps/SKILL.md"),
    "OfflineMap":       ("none; run-mode table", "none", SK + "kx-offline-map/reference/component-schema.md"),
    "QuadMap":          ("none; run-mode table", "none", SK + "kx-quad-map/reference/component-schema.md"),
    "Graph":            ("none; run-mode table", "none", SK + "kx-specialist/reference/component-schemas.md"),
    "TreeView":         ("none; run-mode table", "none", SK + "kx-specialist/reference/component-schemas.md"),
    "Trade":            ("none; note (rebuild as depth chart)", "none", SK + "kx-specialist/reference/component-schemas.md"),
    "EditableList":     ("none; run-mode table (read only)", "none", SK + "kx-specialist/reference/component-schemas.md"),
    "ActionTracker":    ("none; run-mode table (read only)", "none", SK + "kx-specialist/reference/component-schemas.md"),
    "Bitmap":           ("none; note", "none", SK + "kx-specialist/reference/component-schemas.md"),
    "Dataform":         ("none; note (write-back)", "none", SK + "kx-dataform/reference/component-schema.md"),
    "FormBuilder":      ("none; note (write-back)", "none", SK + "kx-formbuilder/reference/component-schema.md"),
    "DataFilter":       ("none; note (filter builder)", "none", SK + "kx-datafilter/SKILL.md"),
    "QueryBuilder":     ("none; note (query builder)", "none", SK + "kx-datafilter/SKILL.md"),
    "Breadcrumbs":      ("none; note (navigation)", "none", SK + "kx-breadcrumbs/SKILL.md"),
    "NavigationMenu":   ("none; note (navigation)", "none", SK + "kx-basiccomponents-containers/SKILL.md"),
    "Button":           ("none; note (actions)", "none", SK + "kx-button/reference/component-schema.md"),
    "TextToSpeech":     ("none; note", "none", SK + "kx-texttospeech/SKILL.md"),
}
# BasicComponents definitionId -> ComponentName (kx-dashboard-core/SKILL.md, Component Registry)
BASIC_DEFS = {"16": "Dropdown", "33": "TextInput", "25": "Button", "15": "DatePicker",
              "34": "SelectionControls", "36": "TextToSpeech", "17": "Text", "35": "NavigationMenu"}
CONTAINERS = {"Tabs", "Panel", "FlexPanel", "Accordion", "OverlayPanel"}
INPUTS = {"Dropdown", "DatePicker", "TextInput", "SelectionControls", "PlayBack"}
TABLE_GAPS = {"Heatmap", "Radar", "Sankey", "Sunburst", "Contour", "CompareChart", "ChartVega",
              "Chart3D", "GeoMap", "OfflineMap", "QuadMap", "Graph", "TreeView", "EditableList",
              "ActionTracker", "Gauge"}
GAP_ADVICE = {
    "Gauge": "Shown as a one-row table with a gradient over the gauge Min..Max range.",
    "Heatmap": "KX Heatmap is a treemap. Shown as a table; a bar chart sorted by the size column is a close alternative.",
    "Radar": "Shown as a table; a bar chart with the radar axis column on x is a close alternative.",
    "Sankey": "Shown as a table of the flows.",
    "Sunburst": "Shown as a table of the hierarchy.",
    "Contour": "Shown as a table; a scatter chart can approximate a sparse surface.",
    "CompareChart": "Shown as a table.",
    "ChartVega": "Vega-lite spec not portable; shown as a table.",
    "Chart3D": "No 3D charts; shown as a table, or split into 2D charts by hand.",
    "GeoMap": "No map cells; shown as a table of coordinates.",
    "OfflineMap": "No map cells; shown as a table of coordinates.",
    "QuadMap": "No map cells; shown as a table of coordinates.",
    "Graph": "No network graph; shown as a table of edges.",
    "TreeView": "No tree; shown as a table of nodes.",
    "Trade": "Order book widget with its own kdb+ connection. Rebuild as a stepArea depth chart with a numeric x column (see the FX example notebook).",
    "EditableList": "Read-only table; editing a watchlist needs write-back, which notebooks do not run automatically.",
    "ActionTracker": "Read-only table; the alert workflow is not portable.",
    "Bitmap": "Server-rendered image (EmbedPy/matplotlib); no notebook equivalent.",
    "Dataform": "Write-back form. Notebooks never auto-run DDL/DML; port the submit logic to an INSERT the user runs, or to the ingestion side (QWP).",
    "FormBuilder": "Write-back form. Notebooks never auto-run DDL/DML; port the submit logic to an INSERT the user runs, or to the ingestion side (QWP).",
    "DataFilter": "Visual filter builder. Use notebook variables in the WHERE clause instead.",
    "QueryBuilder": "Visual query builder. Write the query in a SQL cell instead.",
    "Breadcrumbs": "Navigation has no notebook equivalent; use one notebook tab per screen.",
    "NavigationMenu": "Navigation has no notebook equivalent; use one notebook tab per screen.",
    "Button": "Buttons trigger actions; notebooks have no actions. Use variables and per-cell refresh.",
    "TextToSpeech": "No audio output in notebooks.",
}
# The 10.3+ console (questdb/ui #635, notebook dashboards) has panels, custom ECharts
# charts, column formats and click to filter; these replace the fallbacks above.
PANEL_REGISTRY = {
    "Gauge":      ("sql cell, draw mode, gauge or bullet panel", "direct"),
    "Heatmap":    ("sql cell, draw mode, treemap panel", "direct"),
    "Radar":      ("sql cell, draw mode, custom ECharts radar", "partial"),
    "TreeView":   ("sql cell, draw mode, custom ECharts tree (one column per level)", "partial"),
    "Sankey":     ("sql cell, draw mode, sankey panel", "partial"),
    "Sunburst":   ("sql cell, draw mode, sunburst panel", "partial"),
    "Graph":      ("sql cell, draw mode, graph panel on the edges", "partial"),
    "OfflineMap": ("sql cell, draw mode, world map panel (points)", "partial"),
    "QuadMap":    ("sql cell, draw mode, world map panel (points)", "partial"),
}
PANEL_ADVICE = {
    "GeoMap": "Its point layers are not documented in kx-skills; rebuild as a world map panel (visual map, points: lat, lon) by hand. No street tiles or satellite view.",
    "TreeView": "Shown as a table; a custom ECharts tree needs one path column per level, built in SQL with one self-join per level.",
    "Contour": "Shown as a table; the custom ECharts series contour can draw it by hand.",
    "ChartVega": "Vega-lite spec not portable; shown as a table. Rewrite it as a custom ECharts option by hand.",
    "Radar": "Shown as a table.",
    "Trade": "Order book widget with its own kdb+ connection and no data source. Rebuild as an orderBook panel (price, size, side columns from one query).",
    "OfflineMap": "No point or circle layer with lat/lng columns; shown as a table.",
    "QuadMap": "No point layer with lat/lng coordinates; shown as a table.",
}
VISUAL_TYPES = ["stat", "gauge", "bullet", "orderBook", "stateTimeline", "uptime", "treemap", "sunburst",
                "graph", "sankey", "chord", "map", "liquidityHeatmap", "volumeProfile", "footprint", "planTree"]
VISUAL_ROLES = ["value", "label", "caption", "change", "target", "time", "end", "lane", "state", "from", "to",
                "lat", "lon", "group", "region", "price", "size", "buy", "sell", "text", "path", "sparkline",
                "line", "open", "high", "low", "close"]
TONES = HUES + ["positive", "negative", "warning", "info", "accent", "neutral", "muted"] + \
    [f"series{i}" for i in range(1, 9)]
FORMAT_KINDS = ["number", "percent", "price", "bytes", "duration", "text"]
TREE_LEVELS = 3   # inferred default depth of a TreeView; fill_translations follows the query's level columns
# apply_notebook_state keys added by the 10.3 console (questdb/ui src/consts/shared-definitions.json)
QUERY_MODERN = ["heatmap", "color_scale", "series_colors", "category_colors", "role_colors", "band", "range",
                "box", "percent_stack", "pie_shape", "scatter"]
VISUAL_OPTIONS = ["min", "max", "animate_digits", "state_mappings", "source", "order_book", "footprint_trades",
                  "price_interval", "map_mode", "color_scale", "point_color", "base_color", "category_colors",
                  "bar_colors", "stat_series"]


def die(msg):
    sys.stderr.write("convert.py: " + msg + "\n")
    sys.exit(2)


# ---------------------------------------------------------------- small helpers
def is_ref(v, kind):
    return isinstance(v, dict) and v.get("_dashboardsType") == kind and "value" in v


def walk_refs(obj, kind, out=None):
    """Collect values of {_dashboardsType: kind, value} bindings anywhere in obj, in order."""
    if out is None:
        out = []
    if is_ref(obj, kind):
        if obj["value"] not in out and obj["value"] != "":
            out.append(obj["value"])
    elif isinstance(obj, dict):
        for k, v in obj.items():
            if k in ("widgets", "components"):
                continue
            walk_refs(v, kind, out)
    elif isinstance(obj, list):
        for v in obj:
            walk_refs(v, kind, out)
    return out


def walk_actions(obj, out=None):
    if out is None:
        out = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in ("widgets", "components"):
                continue
            if k == "Actions" and isinstance(v, list):
                out.extend(a for a in v if isinstance(a, dict))
            else:
                walk_actions(v, out)
    elif isinstance(obj, list):
        for v in obj:
            walk_actions(v, out)
    return out


def classify(comp):
    key = comp.get("key", "")
    if key == "BasicComponents":
        defid = str(comp.get("definitionId", ""))
        name = ((comp.get("options") or {}).get("Basics") or {}).get("ComponentName")
        return BASIC_DEFS.get(defid) or name or "BasicComponents"
    return key or "Unknown"


def basics(comp):
    o = comp.get("options") or {}
    return o.get("Basics") or o.get("Basic") or {}   # Graph uses "Basic" (kx-dashboard-core hazard 11)


def title_of(comp):
    b = basics(comp)
    return str(b.get("Name") or b.get("Title") or b.get("Label") or "").strip()


def slug(s):
    s = re.sub(r"[^A-Za-z0-9]+", "-", s).strip("-").lower()
    return s or "screen"


def did(*parts):
    return str(uuid.uuid5(NS, "/".join(str(p) for p in parts)))


def clamp(v, lo, hi):
    return max(lo, min(hi, v))


def hex_to_hue(color):
    """Nearest console hue name for a KX hex color (inferred mapping by hue angle)."""
    if not isinstance(color, str):
        return None
    m = re.fullmatch(r"#?([0-9a-fA-F]{6})", color.strip())
    if not m:
        return None
    r, g, b = (int(m.group(1)[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
    h, s, v = colorsys.rgb_to_hsv(r, g, b)
    if s < 0.15 or v < 0.15:
        return None
    deg = h * 360
    if 45 <= deg < 70 and v < 0.6:
        return "olive"
    for limit, name in ((15, "red"), (40, "orange"), (60, "amber"), (90, "lime"), (150, "green"),
                        (200, "teal"), (255, "blue"), (290, "purple"), (340, "pink"), (361, "red")):
        if deg < limit:
            return name
    return None


def refresh_from_seconds(sec):
    """KX _subscriptionInterval is in seconds (kx-query/SKILL.md hazard 6)."""
    try:
        sec = float(sec)
    except (TypeError, ValueError):
        return None, "non-numeric polling interval"
    if sec <= 0:
        return None, "non-positive polling interval"
    ms = int(round(sec * 1000))
    ms = clamp(ms, 50, 3600 * 1000)
    if ms % 60000 == 0:
        return f"{ms // 60000}m", None
    if ms % 1000 == 0:
        return f"{ms // 1000}s", None
    return f"{ms}ms", None


def refresh_rank(r):
    if r is None or r is False:
        return float("inf")
    m = re.fullmatch(r"(\d+)(ms|s|m)", r)
    n = int(m.group(1))
    return n * {"ms": 1, "s": 1000, "m": 60000}[m.group(2)]


def split_statements(sql):
    """Split on ; outside quotes and -- / block comments. Used by --check."""
    out, cur, i, n = [], [], 0, len(sql)
    while i < n:
        c = sql[i]
        if c == "'" or c == '"':
            j = i + 1
            while j < n and sql[j] != c:
                j += 1
            cur.append(sql[i:j + 1]); i = j + 1; continue
        if sql.startswith("--", i):
            j = sql.find("\n", i)
            j = n if j < 0 else j
            cur.append(sql[i:j]); i = j; continue
        if sql.startswith("/*", i):
            j = sql.find("*/", i + 2)
            j = n if j < 0 else j + 2
            cur.append(sql[i:j]); i = j; continue
        if c == ";":
            out.append("".join(cur)); cur = []; i += 1; continue
        cur.append(c); i += 1
    out.append("".join(cur))

    def has_code(s):
        s = re.sub(r"--[^\n]*", "", s)
        s = re.sub(r"/\*.*?\*/", "", s, flags=re.S)
        return s.strip() != ""
    return [s for s in out if has_code(s)]


def html_to_markdown(text):
    t = text or ""
    t = re.sub(r"(?is)<\s*br\s*/?>", "\n", t)
    for n in range(1, 7):
        t = re.sub(rf"(?is)<h{n}[^>]*>(.*?)</h{n}>", lambda m, n=n: "\n" + "#" * n + " " + m.group(1).strip() + "\n", t)
    t = re.sub(r"(?is)<(strong|b)\b[^>]*>(.*?)</\1>", r"**\2**", t)
    t = re.sub(r"(?is)<(em|i)\b[^>]*>(.*?)</\1>", r"*\2*", t)
    t = re.sub(r"(?is)<code\b[^>]*>(.*?)</code>", r"`\1`", t)
    t = re.sub(r"(?is)<li\b[^>]*>(.*?)</li>", r"\n- \1", t)
    t = re.sub(r"(?is)<a\b[^>]*href=\"([^\"]*)\"[^>]*>(.*?)</a>", r"[\2](\1)", t)
    t = re.sub(r"(?is)</?p\b[^>]*>", "\n", t)
    t = re.sub(r"(?s)<[^>]+>", "", t)
    t = html.unescape(t)
    t = re.sub(r"[ \t]+\n", "\n", t)
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t.strip()


# ---------------------------------------------------------------- ViewState -> variables
def flatten_viewstate(vs):
    """Yield (path, node) for every ViewState leaf except the system groups."""
    out = []

    def rec(prefix, node):
        for k, v in node.items():
            if not isinstance(v, dict):
                continue
            path = f"{prefix}/{k}" if prefix else k
            if not prefix and k in ("_settings", ".settings"):
                continue
            if v.get("_viewType") is True:
                out.append((path, v))
            else:
                rec(path, v)
    rec("", vs or {})
    return out


def q_temporal_to_iso(s):
    """kdb text forms to ISO: 2024.01.02 -> 2024-01-02, 2024.01.02D10:00 -> 2024-01-02T10:00."""
    s = s.strip()
    m = re.fullmatch(r"(\d{4})[.\-](\d{2})[.\-](\d{2})(?:[DT ](.*))?", s)
    if not m:
        return None
    d = f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    return d if not m.group(4) else f"{d}T{m.group(4)}"


def sql_quote(s):
    return "'" + str(s).replace("'", "''") + "'"


def rolling_expr(default, vtype):
    """KX rolling syntax: NOW, NOW+x, NOW-x, NOW+hh:mm:ss.sss (kx-dashboard-core/SKILL.md)."""
    s = str(default).strip().upper()
    if s == "NOW":
        return "now()", None
    m = re.fullmatch(r"NOW([+-])(\d+):(\d{2}):(\d{2})(?:\.(\d{1,3}))?", s)
    if m:
        sign = -1 if m.group(1) == "-" else 1
        ms = ((int(m.group(2)) * 60 + int(m.group(3))) * 60 + int(m.group(4))) * 1000 + int((m.group(5) or "0").ljust(3, "0"))
        if ms % 1000 == 0:
            return f"dateadd('s', {sign * ms // 1000}, now())", None
        return f"dateadd('T', {sign * ms}, now())", None
    m = re.fullmatch(r"NOW([+-])(\d+)", s)
    if m:
        sign = -1 if m.group(1) == "-" else 1
        return (f"dateadd('d', {sign * int(m.group(2))}, now())",
                "unit of NOW+x / NOW-x is not documented; assumed days (inferred)")
    return "now()", f"unrecognised rolling value {default!r}; defaulted to now()"


def variable_value(node):
    """Notebook variable values are raw SQL expressions (dashboards-mcp.md, Variables)."""
    t = node.get("_type", "symbol")
    d = node.get("_default", "")
    notes = []
    if node.get("_rolling"):
        expr, note = rolling_expr(d, t)
        if note:
            notes.append(note)
        return expr, notes
    if t in ("symbol", "string"):
        return sql_quote(d), notes
    if t in ("int", "long", "float"):
        try:
            float(d)
            return str(d), notes
        except (TypeError, ValueError):
            notes.append(f"non-numeric default {d!r} for {t}")
            return "null", notes
    if t == "boolean":
        return ("true" if str(d).lower() in ("true", "1", "1b") else "false"), notes
    if t == "list":
        items = d if isinstance(d, list) else []
        if not items:
            notes.append("empty list default; IN @var with () matches nothing")
        lt = node.get("_listtype", "symbol")
        if lt in ("int", "long", "float"):
            return "(" + ", ".join(str(x) for x in items) + ")", notes
        return "(" + ", ".join(sql_quote(x) for x in items) + ")", notes
    if t in ("date", "datetime", "timestamp", "month", "time", "second", "minute", "timespan"):
        if d in ("", None):
            notes.append("empty temporal default; set a value before running")
            return "null", notes
        iso = q_temporal_to_iso(str(d))
        if t == "month":
            m = re.fullmatch(r"(\d{4})[.\-](\d{2})", str(d))
            if m:
                return sql_quote(f"{m.group(1)}-{m.group(2)}"), notes + ["month passed as 'YYYY-MM' interval string (inferred)"]
        if iso:
            return sql_quote(iso), notes + (["temporal default passed as an ISO string literal; QuestDB casts it on comparison with a timestamp (inferred)"] if t != "date" else [])
        return sql_quote(d), notes + [f"{t} default kept as written"]
    if t == "dict":
        notes.append("dict ViewState has no SQL equivalent; value left as a string")
        return sql_quote(json.dumps(d, sort_keys=True)), notes
    notes.append(f"unknown ViewState type {t!r}; value quoted")
    return sql_quote(d), notes


def make_var_names(paths):
    names, used = {}, set()
    for p in paths:
        base = re.sub(r"[^A-Za-z0-9_]", "_", p.replace("/", "_")).strip("_") or "v"
        base = re.sub(r"_+", "_", base)
        if base[0].isdigit():
            base = "v_" + base
        if base.lower() in RESERVED_VARS or base.lower() in SQL_WORDS:
            base = base + "_v"
        name, i = base, 2
        while name.lower() in used:
            name, i = f"{base}_{i}", i + 1
        used.add(name.lower())
        names[p] = name
    return names


# ---------------------------------------------------------------- converter
class Converter:
    def __init__(self, dash, source_name, console="10.3"):
        self.d = dash
        self.console = console
        self.modern = console != "10.2"   # panels, formats, click to filter (10.3+ console)
        self.source_name = source_name
        self.data = dash.get("data") or {}
        self.vs_nodes = OrderedDict(flatten_viewstate(dash.get("viewState") or {}))
        self.ds_report = OrderedDict()
        self.widgets = []
        self.gaps = []
        self.warnings = []
        self.used_vs = []

    # ---------------- data sources
    def ds_info(self, name):
        if name in self.ds_report:
            return self.ds_report[name]
        src = self.data.get(name)
        info = OrderedDict(name=name)
        if src is None:
            info.update(missing=True, data_type=None, notes=["referenced but not defined in dashboard data"])
            self.warnings.append(f"data source {name!r} is referenced but not defined")
            self.ds_report[name] = info
            return info
        dt = src.get("_dataType", "query")
        sub = src.get("_subscriptionType", "static")
        info["data_type"] = dt
        info["connection"] = src.get("_connection", "")
        info["subscription"] = sub
        info["interval_s"] = src.get("_subscriptionInterval") if sub == "polling" else None
        info["columns"] = list(src.get("_columns") or [])
        params = []
        if dt == "analytic":
            info["analytic"] = src.get("_selectedAnalytic", "")
            raw_params = src.get("_analyticParams") or []
        elif dt == "virtual":
            raw_params = src.get("_virtualParams") or []
        else:
            raw_params = src.get("_queryParams") or []
        for p in raw_params:
            val = p.get("value", "")
            m = re.fullmatch(r"<%(.+?)%>", str(val).strip()) if isinstance(val, str) else None
            entry = OrderedDict(name=p.get("name", p.get("id", "")), type=p.get("type", ""))
            if m and (p.get("isViewState", True)):
                entry["viewstate"] = m.group(1)
                self.mark_vs(m.group(1))
            else:
                entry["literal"] = val
            params.append(entry)
        info["params"] = params
        if dt == "virtual":
            info["source_text"] = src.get("_virtualQueryString", "")
            info["language"] = "javascript"
        elif dt == "pykx":
            info["source_text"] = src.get("_queryString", "")
            info["language"] = "python (pykx)"
        elif dt == "analytic":
            info["source_text"] = info["analytic"]
            info["language"] = "q function name"
        else:
            info["source_text"] = src.get("_queryString", "")
            info["language"] = "q" if dt != "builder" else "q (query builder output)"
        inline = re.findall(r"<%(.+?)%>", info["source_text"] or "")
        for v in inline:
            self.mark_vs(v)
        if inline:
            info["inline_viewstates"] = inline
        if src.get("_hasUpdateQuery"):
            info["update_query"] = src.get("_updateQueryString", "")
        notes = []
        if dt == "virtual":
            notes.append("virtual (browser JavaScript) source: fold the transform into the SQL of its upstream source")
        if dt == "pykx":
            notes.append("PyKX source: Python on the kdb+ process; rewrite as SQL")
        if dt == "analytic":
            notes.append("analytic: named server-side q function; port its body, not just its name")
        if sub in ("streaming", "subscription"):
            notes.append(f"streaming subscription mapped to per-cell polling every {STREAMING_REFRESH} (inferred)")
        if src.get("_hasUpdateQuery"):
            notes.append("incremental update query has no notebook equivalent; each refresh re-runs the full query")
        if src.get("_dataType") == "query" and str(src.get("_dataSource", "kdb")) != "kdb":
            notes.append(f"_dataSource is {src.get('_dataSource')!r}")
        info["notes"] = notes
        info["used_by"] = []
        if dt == "virtual":
            ups = [p.get("value") for p in raw_params if isinstance(p.get("value"), str) and p.get("value") in self.data]
            info["upstream"] = ups
            for u in ups:
                if u != name:
                    self.ds_info(u)["used_by"].append(f"upstream of virtual source {name}")
                    notes.append(f"transforms the rows of {u!r}")
        info["translate"] = dt in ("query", "analytic", "builder", "pykx", "virtual")
        self.ds_report[name] = info
        return info

    def refresh_for(self, names):
        best = None
        for n in names:
            info = self.ds_info(n)
            sub = info.get("subscription")
            r = None
            if sub == "polling":
                r, err = refresh_from_seconds(info.get("interval_s"))
                if err:
                    self.warnings.append(f"{n}: {err}")
            elif sub in ("streaming", "subscription"):
                r = STREAMING_REFRESH
            if r and (best is None or refresh_rank(r) < refresh_rank(best)):
                best = r
        return best

    def mark_vs(self, path):
        if path not in self.used_vs:
            self.used_vs.append(path)

    def placeholder(self, ds_name, role=None):
        """Comment block with the q (TODO(translate)) plus one placeholder SELECT."""
        info = self.ds_info(ds_name)
        lines = []
        sub = info.get("subscription") or "static"
        if sub == "polling":
            sub = f"polling every {info.get('interval_s')}s"
        head = f"-- {TODO} data source \"{ds_name}\" ({info.get('data_type')}, {sub}"
        if info.get("connection"):
            head += f", connection {info['connection']}"
        lines.append(head + ")")
        if role:
            lines.append(f"-- Role: {role}")
        if info.get("columns"):
            lines.append("-- Expected columns: " + ", ".join(info["columns"]))
        for p in info.get("params") or []:
            if "viewstate" in p:
                lines.append(f"-- Param {p['name']} ({p['type']}) = @{self.var_names.get(p['viewstate'], '?')}"
                             f"  (ViewState {p['viewstate']})")
            else:
                lines.append(f"-- Param {p['name']} ({p['type']}) = literal {p.get('literal')!r}")
        lang = info.get("language") or "q"
        lines.append(f"-- Source {lang}, verbatim in the conversion report; here ';' is shown as '；':")
        for ln in (info.get("source_text") or "").splitlines() or [""]:
            lines.append("--   " + ln.replace(";", "；"))
        for n in info.get("notes") or []:
            lines.append("-- Note: " + n)
        lines.append(f"SELECT '{TODO}: {ds_name}' AS todo")
        return "\n".join(lines)

    # ---------------- layout flattening
    def flatten_screen(self, screen):
        """Return items: dict(widget, comp, kind, row, col, rowSpan, colSpan, section)."""
        items = []
        top = sorted(screen.get("widgets") or [],
                     key=lambda w: ((w.get("layout") or {}).get("row") or 0, (w.get("layout") or {}).get("column") or 0))
        shift = 0
        for w in top:
            lay = w.get("layout") or {}
            row = (lay.get("row") or 0) + shift
            col = lay.get("column") or 0
            rs = lay.get("rowSpan") or 4
            cs = lay.get("colSpan") or KX_COLS
            comp = w.get("component") or {}
            kind = classify(comp)
            if kind in CONTAINERS:
                added = self.flatten_container(w, comp, kind, row, col, rs, cs, items, None)
                shift += max(0, added - rs)
            else:
                items.append(dict(widget=w, comp=comp, kind=kind, row=row, col=col, rowSpan=rs, colSpan=cs,
                                  section=None))
        return items

    def flatten_container(self, w, comp, kind, row, col, rs, cs, items, parent_section):
        """Lay the container's children out inside its rectangle; returns rows used."""
        children = comp.get("widgets") or []
        opts = comp.get("options") or {}
        sx, sy = cs / KX_COLS, rs / KX_ROWS   # inferred: children use a 36x24 grid inside the container
        title = (basics(comp).get("Name") or "").strip()
        self.widgets.append(self.widget_entry(w, comp, kind, None, notes=[
            "container flattened; children are placed inside its rectangle"
            + ("; one markdown section cell per tab" if kind in ("Tabs", "Accordion") else "")]))
        if kind in ("Tabs", "Accordion"):
            sections = opts.get("Items") or opts.get("Sections") or []
            groups = []
            for i, it in enumerate(sections):
                sid = it.get("Id")
                name = it.get("Name") or it.get("Title") or f"Section {i + 1}"
                kids = [c for c in children
                        if c.get("containerId") == sid or (c.get("component") or {}).get("containerId") == sid]
                groups.append((name, kids))
            orphan = [c for c in children if not any(c in g for _, g in groups)]
            if orphan:
                groups.append(("Other", orphan))
                self.warnings.append(f"{kind} {comp.get('id')}: {len(orphan)} children without a matching section id")
            cur = row
            for name, kids in groups:
                label = f"{title}: {name}" if title else name
                items.append(dict(widget=None, comp=None, kind="_section", row=cur, col=col, rowSpan=1,
                                  colSpan=cs, section=label, container=comp.get("id")))
                cur += 1
                used = self.place_children(kids, row=cur, col=col, sx=sx, sy=sy, items=items, section=label)
                cur += max(used, 1)
            return cur - row
        if kind == "FlexPanel":
            # inferred: flex children have null row/column; flow them left to right, wrapping at the width
            cur_row, cur_col, line_h = row, col, 0
            for c in children:
                lay = c.get("layout") or {}
                ccs = max(1, round((lay.get("colSpan") or KX_COLS) * sx))
                crs = max(1, round((lay.get("rowSpan") or 4) * sy))
                if cur_col + ccs > col + cs and cur_col > col:
                    cur_row, cur_col, line_h = cur_row + line_h, col, 0
                ck = classify(c.get("component") or {})
                items.append(dict(widget=c, comp=c.get("component") or {}, kind=ck, row=cur_row, col=cur_col,
                                  rowSpan=crs, colSpan=ccs, section=parent_section))
                cur_col += ccs
                line_h = max(line_h, crs)
            return max(rs, cur_row + line_h - row)
        used = self.place_children(children, row=row, col=col, sx=sx, sy=sy, items=items, section=parent_section)
        return max(rs, used)

    def place_children(self, kids, row, col, sx, sy, items, section):
        bottom = 0
        for c in sorted(kids, key=lambda k: ((k.get("layout") or {}).get("row") or 0,
                                             (k.get("layout") or {}).get("column") or 0)):
            lay = c.get("layout") or {}
            r = round((lay.get("row") or 0) * sy)
            cc = round((lay.get("column") or 0) * sx)
            rs = max(1, round((lay.get("rowSpan") or 4) * sy))
            cs = max(1, round((lay.get("colSpan") or KX_COLS) * sx))
            comp = c.get("component") or {}
            kind = classify(comp)
            if kind in CONTAINERS:
                used = self.flatten_container(c, comp, kind, row + r, col + cc, rs, cs, items, section)
                bottom = max(bottom, r + used)
            else:
                items.append(dict(widget=c, comp=comp, kind=kind, row=row + r, col=col + cc, rowSpan=rs,
                                  colSpan=cs, section=section))
                bottom = max(bottom, r + rs)
        return bottom

    # ---------------- report entries
    def widget_entry(self, w, comp, kind, item, notes=None, cell=None, fidelity=None):
        reg = REGISTRY.get(kind, ("none; " + ("table" if walk_refs(comp, "data") else "note"), "none", None))
        if isinstance(cell, dict) and cell.get("_equiv"):
            reg = (cell["_equiv"][0], cell["_equiv"][1], reg[2])
        lay = (w or {}).get("layout") or {}
        e = OrderedDict()
        e["widget_id"] = (w or {}).get("id")
        e["component_id"] = comp.get("id")
        e["kx_component"] = kind
        e["key"] = comp.get("key")
        e["definition_id"] = comp.get("definitionId")
        e["title"] = title_of(comp) or None
        e["kx_layout"] = OrderedDict((k, lay.get(k)) for k in ("row", "column", "rowSpan", "colSpan"))
        e["notebook_equivalent"] = reg[0]
        e["fidelity"] = fidelity or reg[1]
        e["kx_source"] = reg[2]
        e["data_sources"] = walk_refs(comp, "data")
        e["viewstates"] = walk_refs(comp, "viewstate")
        e["notebook_cell"] = cell
        e["notes"] = notes or []
        return e

    # ---------------- cells
    def new_cell(self, name, value, ctype="sql", mode=None, chart=None, hl=None, refresh=None, kind="table",
                 formats=None, click=None):
        """A cell with every apply_notebook_state key; build_notebook drops the 10.3 keys for 10.2."""
        return OrderedDict(
            id=None, name=(name or None) and name[:100], value=value, preserve_value=None, type=ctype,
            mode=mode, auto_refresh=refresh, editor_height=None, result_height=None,
            view=None if ctype == "markdown" else "result", chart_config=chart, grid=None,
            highlight_config=hl, formats=formats or None,
            interactions=OrderedDict(click=click) if click else None, _kind=kind)

    # ---------------- chart_config builders (every key of the 10.3 schema; trimmed for 10.2)
    @staticmethod
    def query_conf(ctype, y_columns=None, ohlc=None, partition_by_column=None, axis=None, name=None, **extra):
        q = OrderedDict(type=ctype, y_columns=y_columns, ohlc=ohlc, partition_by_column=partition_by_column,
                        axis=axis, enabled=None, name=name)
        for k in QUERY_MODERN:
            q[k] = extra.get(k)
        return q

    @staticmethod
    def chart_conf(x_column=None, queries=None, right_axis=None, visual=None, custom=None, horizontal=None,
                   left_axis=None):
        cc = OrderedDict(x_column=x_column, queries=queries if queries is not None else [], right_axis=right_axis,
                         visual=visual, custom_option_json=custom, horizontal=horizontal,
                         scatter_color_scales=None, references=None, single_query=None)
        if left_axis:
            cc["left_axis"] = left_axis
        return cc

    @staticmethod
    def visual_conf(vtype, columns, **opts):
        cols = OrderedDict((r, None) for r in VISUAL_ROLES)
        cols.update(columns)
        v = OrderedDict(type=vtype, columns=cols)
        for k in VISUAL_OPTIONS:
            v[k] = opts.get(k)
        return v

    def panel_cell(self, title, ds, vtype, columns, role, notes, equiv, formats=None, click=None, **opts):
        """A draw-mode cell showing a 10.3 panel over the first statement of one data source."""
        info = self.ds_info(ds)
        missing = [f"{r}" for r, c in columns.items() if c is None and r in ("value", "from", "to", "lat", "lon")]
        if missing:
            notes.append(f"panel roles {missing} not found in the KX settings; set them after translation")
        want = []
        for r, c in columns.items():
            for col in (c if isinstance(c, list) else [c]):
                if col and col not in want:
                    want.append(col)
        if want:
            notes.append(f"{vtype} panel reads columns {want}: the translation must return them")
            if info.get("columns") and not set(want) <= set(info["columns"]):
                notes.append(f"columns {sorted(set(want) - set(info['columns']))} are not in the data source's "
                             "column list")
        chart = self.chart_conf(visual=self.visual_conf(vtype, columns, **opts))
        cell = self.new_cell(title, self.placeholder(ds, role=role), mode="draw", chart=chart,
                             refresh=self.refresh_for([ds]), kind="chart", formats=formats, click=click)
        cell["_equiv"] = equiv
        return cell

    def click_for(self, vs_ref, column, notes, what):
        """A click interaction that sets the variable of a KX ViewState from a column."""
        if not (self.modern and is_ref(vs_ref, "viewstate") and vs_ref.get("value")):
            return None
        var = self.var_names.get(vs_ref["value"])
        if not var:
            return None
        if not column:
            notes.append(f"{what} publishes to ViewState {vs_ref['value']}, but the column is not named: "
                         "set the click column by hand")
            return None
        notes.append(f"{what}: a click sets @{var} from column {column} (click to filter)")
        return OrderedDict(variable=var, column=column)

    def format_from_kx(self, column, fmt, notes, thresholds=None, base_tone=None):
        """A 10.3 column format from KX Format/Precision/Prefix/Suffix (gauge, grid)."""
        if not (self.modern and column):
            return None
        fmt = fmt or {}
        kind = {"Number": "number", "Formatted Number": "number", "Smart Number": "number",
                "Percentage": "percent", "General": None}.get(fmt.get("Format"), None)
        f = OrderedDict(column=column, kind=kind, decimals=None, compact=None, prefix=None, suffix=None,
                        thresholds=thresholds or None, base_tone=base_tone, sign_tone=None, visual=None)
        if fmt.get("Format") in ("Number", "Formatted Number", "Smart Number", "Percentage") and \
                isinstance(fmt.get("Precision"), (int, float)):
            f["decimals"] = int(fmt["Precision"])
        if fmt.get("Format") == "Smart Number":
            f["compact"] = True
        if fmt.get("Format") == "Percentage":
            notes.append(f"column {column}: KX Percentage format shown as percent, which expects a fraction "
                         "(0.05 = 5%) (inferred: check the KX values are fractions)")
        for k in ("Prefix", "Suffix"):
            if fmt.get(k):
                f[k.lower()] = str(fmt[k])[:16]
        if all(f[k] is None for k in ("kind", "decimals", "compact", "prefix", "suffix", "thresholds",
                                      "base_tone")):
            return None
        return f

    def chartgl_cell(self, comp, title, notes):
        o = comp.get("options") or {}
        layers = [L for L in (o.get("Layers") or []) if L.get("Enabled", True) is not False]
        yaxes = o.get("Yaxes") or []
        xaxes = o.get("Xaxes") or []

        def axis_of(L):
            m = re.search(r"(\d+)$", str(L.get("YAxisId") or "Y-Axis 1"))
            i = int(m.group(1)) - 1 if m else 0
            return yaxes[i] if 0 <= i < len(yaxes) else {}
        stacked = any(a.get("Stacked") for a in yaxes) or any(a.get("Stacked") for a in xaxes)
        first_y = yaxes[0] if yaxes else {}
        groups = OrderedDict()
        x_cols = []
        horizontal = []
        click = None
        for L in layers:
            t = L.get("_Type")
            ax = axis_of(L)
            side = "right" if ax is not first_y and ax.get("Position") == "Right" else "left"
            name = L.get("Name") or None
            if t == "Line":
                line = L.get("Line") or {}
                stepped = ((line.get("Interpolation") or {}).get("Interpolation") == "Stepped")
                filled = line.get("Fill", "No Fill") not in ("No Fill", "", None)
                nt = ("stepArea" if filled else "stepLine") if stepped else ("area" if filled else "line")
                if (line.get("Interpolation") or {}).get("Interpolation") == "Monotone":
                    notes.append(f"layer {name}: monotone interpolation drawn as straight segments")
                if line.get("LineStyle") not in (None, "None"):
                    notes.append(f"layer {name}: {line.get('LineStyle')} line style not carried")
            elif t == "Bar":
                nt = "stackedBar" if stacked else "bar"
                if (L.get("Bars") or {}).get("BarOrientation") == "Horizontal":
                    if self.modern:
                        horizontal.append(name)
                    else:
                        notes.append(f"layer {name}: horizontal bars drawn vertical")
            elif t == "Waterfall":
                nt = "bar"
                notes.append(f"layer {name}: Waterfall drawn as plain bars; compute running totals in SQL if needed")
            elif t == "Bubble":
                nt = "scatter"
                rd = (L.get("Bubbles") or {}).get("RadiusData")
                if rd and rd != "Fixed Size":
                    if self.modern:
                        notes.append(f"layer {name}: bubble radius column {rd!r} sizes the scatter points")
                    else:
                        notes.append(f"layer {name}: bubble radius column {rd!r} dropped (scatter)")
            elif t == "Candlestick":
                nt = "candlestick"
            else:
                notes.append(f"layer {name or L.get('_Id')}: {t} layer has no notebook equivalent and was dropped"
                             + (" (add the reference value as a constant column in SQL)" if t == "Baseline" else ""))
                self.gaps.append(OrderedDict(item=f"ChartGL {t} layer", where=title, fallback="dropped; see notes"))
                continue
            ds = (L.get("Data") or {}).get("value") if is_ref(L.get("Data"), "data") else None
            if not ds:
                notes.append(f"layer {name}: no data source binding; skipped")
                continue
            if L.get("XAxis") and L.get("XAxis") not in x_cols:
                x_cols.append(L.get("XAxis"))
            if L.get("ColorData") not in (None, "", "None"):
                part = L.get("ColorData")
                notes.append(f"layer {name}: ColorData {part!r} mapped to partition_by_column (inferred)")
            else:
                part = None
            size = None
            if t == "Bubble" and self.modern:
                rd = (L.get("Bubbles") or {}).get("RadiusData")
                size = rd if rd and rd != "Fixed Size" else None
            key = (ds, nt, side, part, size)
            g = groups.get(key)
            if g is None:
                g = groups[key] = OrderedDict(ds=ds, type=nt, axis=side, names=[], y=[], wildcard=False,
                                              ohlc=None, part=part, size=size)
            if name:
                g["names"].append(name)
            if nt == "candlestick":
                g["ohlc"] = OrderedDict(open=L.get("Open") or "open", high=L.get("High") or "high",
                                        low=L.get("Low") or "low", close=L.get("Close") or "close")
            else:
                y = L.get("YAxis")
                if not y or "*" in str(y):
                    cols = [c for c in (self.ds_info(ds).get("columns") or [])
                            if c != L.get("XAxis") and fnmatch.fnmatchcase(c, str(y or "*"))]
                    if cols:
                        notes.append(f"layer {name}: wildcard y column {y!r} expanded to {cols} from the data source columns")
                        g["y"].extend(c for c in cols if c not in g["y"])
                    else:
                        g["wildcard"] = True
                        notes.append(f"layer {name}: wildcard y column {y!r}; plotting all numeric columns")
                elif y not in g["y"]:
                    g["y"].append(y)
            if L.get("Actions"):
                left = L.get("Actions")
                if click is None:
                    click, left = self.click_from_actions(left, notes, f"layer {name}")
                if left:
                    self.note_actions(left, title)
            if L.get("HighlightRules"):
                notes.append(f"layer {name}: {len(L['HighlightRules'])} point highlight rule(s) not carried (charts have none)")
        if o.get("OverrideRules"):
            notes.append(f"{len(o['OverrideRules'])} chart override rule(s) not carried")
        if not groups:
            return None
        if len(x_cols) > 1:
            notes.append(f"layers use different x columns {x_cols}; notebook charts share the first query's x axis")
        glist = list(groups.values())
        if len(glist) > 1:
            for g in glist:
                if g["type"] in SINGLE_QUERY_TYPES:
                    new = {"stackedBar": "bar", "scatter": "line", "pie": "bar"}[g["type"]]
                    notes.append(f"{g['type']} renders only as a single-query chart; downgraded to {new}")
                    g["type"] = new
        queries, stmts = [], []
        for g in glist:
            q = self.query_conf(g["type"],
                                y_columns=None if (g["type"] == "candlestick" or g["wildcard"]) else list(g["y"]),
                                ohlc=g["ohlc"], partition_by_column=g["part"], axis=g["axis"],
                                name=" / ".join(g["names"]) or None,
                                scatter=OrderedDict(size=g["size"], color=None) if g["size"] else None)
            queries.append(q)
            stmts.append(self.placeholder(g["ds"], role=f"{g['type']} series {q['name'] or ''}".strip()))

        def num(v):
            try:
                return float(v)
            except (TypeError, ValueError):
                return None
        right_axis = None
        if any(g["axis"] == "right" for g in glist):
            rax = next((a for a in yaxes if a.get("Position") == "Right"), {})
            t = rax.get("Title") or {}
            rng = rax.get("Range") or {}
            rnames = [n for g in glist if g["axis"] == "right" for n in g["names"]]
            right_axis = OrderedDict(name=(t.get("LabelString") or " / ".join(rnames) or "Right axis"),
                                     min=num(rng.get("Min")) if rng.get("UseMinMax") else None,
                                     max=num(rng.get("Max")) if rng.get("UseMinMax") else None)
        left_axis = None
        lrng = first_y.get("Range") or {}
        if lrng.get("UseMinMax"):
            if self.modern:
                left_axis = OrderedDict(name=(first_y.get("Title") or {}).get("LabelString") or None,
                                        min=num(lrng.get("Min")), max=num(lrng.get("Max")))
            else:
                notes.append("left axis min/max not carried (the 10.2 apply_notebook_state has right_axis only)")
        if any(a.get("Type") == "Logarithmic" for a in yaxes):
            notes.append("logarithmic axis drawn linear")
        horiz = None
        if horizontal:
            if all(g["type"] in ("bar", "stackedBar") for g in glist):
                horiz = True
            else:
                notes.append(f"layers {horizontal}: horizontal bars drawn vertical (the chart mixes bars with "
                             "other series)")
        chart = self.chart_conf(x_column=x_cols[0] if x_cols else None, queries=queries, right_axis=right_axis,
                                horizontal=horiz, left_axis=left_axis)
        refresh = self.refresh_for([g["ds"] for g in glist])
        return self.new_cell(title, ";\n".join(stmts), mode="draw", chart=chart, refresh=refresh, kind="chart",
                             click=click)

    def click_from_actions(self, actions, notes, what):
        """KX `map` actions on Click write a column of the clicked item into a ViewState: the 10.3
        console's click to filter. Returns (click or None, actions left to report as gaps)."""
        if not self.modern:
            return None, actions
        for i, a in enumerate(actions or []):
            if a.get("_Type") == "map" and a.get("Trigger", "Click") == "Click" and is_ref(a.get("Target"), "viewstate"):
                c = self.click_for(a["Target"], a.get("Current"), notes, f"{what} map action")
                if c:
                    return c, [x for j, x in enumerate(actions) if j != i]
        return None, actions

    def note_actions(self, actions, where):
        for a in actions:
            t = a.get("_Type")
            fb = {"map": "set the notebook variable by hand", "nav": "open the other notebook tab",
                  "query": "per-cell refresh re-runs the query", "url": "put the link in a markdown cell"}.get(t, "none")
            self.gaps.append(OrderedDict(item=f"action {t} ({a.get('Trigger', '')})", where=where, fallback=fb))

    def highlight_from_datagrid(self, comp, notes):
        o = comp.get("options") or {}
        cols = o.get("ColumnsConfiguration") or []
        fields = [c.get("Field") for c in cols if c.get("Field") and c.get("Field") != "*"]
        rules = []

        def rule(**kw):
            r = OrderedDict((k, None) for k in ("kind", "column", "enabled", "display", "applies_to", "color",
                                                "op", "value", "to", "threshold", "unit", "text", "steps",
                                                "base_color", "fill", "high_color"))
            r.update(kw)
            return r
        identity = []
        changes = [c for c in cols if c.get("HighlightChanges")]
        if changes:
            sel = (o.get("Selection") or {}).get("RowSelectionColumn")
            for cand in ([sel] if sel else []) + ["sym", "symbol", "ex", "id"]:
                if cand in fields:
                    identity = [cand]
                    break
            notes.append("HighlightChanges mapped to previous rules (green up, red down); identity_columns "
                         + (f"{identity} chosen by name (inferred)" if identity else "unknown: set them by hand"))
        for c in changes:
            rules.append(rule(kind="previous", column=c["Field"], op="gt", color="green", display="temporary"))
            rules.append(rule(kind="previous", column=c["Field"], op="lt", color="red", display="temporary"))
        opmap = {"==": "eq", "<": "lt", ">": "gt", "<=": "lte", ">=": "gte", "contains": "contains"}
        for hr in o.get("HighlightRules") or []:
            if hr.get("Enabled") is False:
                continue
            src = hr.get("ConditionSource")
            tgt = hr.get("Target")
            col = tgt if src in (None, "", "<this>") else src
            applies = "cell"
            if tgt == "*" or (src not in (None, "", "<this>") and tgt not in (src, None, "")):
                applies = "row"
                if tgt != "*":
                    notes.append(f"rule {hr.get('Name')!r}: colours column {tgt!r} from {src!r}; mapped to whole row")
            if hr.get("TargetElement") not in (None, "background"):
                notes.append(f"rule {hr.get('Name')!r}: {hr.get('TargetElement')} colouring mapped to background")
            pal = [p.get("color") for p in (hr.get("Palette") or []) if isinstance(p, dict)]
            colr = hex_to_hue(hr.get("BackgroundColor") or hr.get("Color") or (pal[0] if pal else None))
            if hr.get("RuleType") == "gradient":
                lo = hex_to_hue(pal[0]) if pal else None
                hi = hex_to_hue(pal[-1]) if pal else None
                rules.append(rule(kind="value", column=col, op="between", value=hr.get("RuleMin"),
                                  to=hr.get("RuleMax"), fill="gradient", color=lo, high_color=hi,
                                  applies_to="cell", display="always"))
                continue
            op = hr.get("ConditionOperator")
            val = hr.get("ConditionValue")
            text = None
            if op in opmap:
                nop = opmap[op]
                if nop == "contains":
                    text, val = str(val), None
                else:
                    try:
                        val = float(val)
                        val = int(val) if val.is_integer() else val
                    except (TypeError, ValueError):
                        if nop != "eq":
                            notes.append(f"rule {hr.get('Name')!r}: non-numeric value for {op}; skipped")
                            continue
            elif op in ("starts with", "ends with"):
                nop = "matches"
                text = ("^" + re.escape(str(val))) if op == "starts with" else (re.escape(str(val)) + "$")
                val = None
            else:
                notes.append(f"rule {hr.get('Name')!r}: operator {op!r} has no equivalent; skipped")
                self.gaps.append(OrderedDict(item=f"Datagrid highlight operator {op}", where=hr.get("Name"),
                                             fallback="none"))
                continue
            rules.append(rule(kind="value", column=col, op=nop, value=val, text=text, color=colr,
                              applies_to=applies, display="always"))
        for c in cols:
            if c.get("RangeHighlightColor") or c.get("HighlightMinValueColor") or c.get("HighlightMaxValueColor"):
                rules.append(rule(kind="value", column=c["Field"], op="between", fill="gradient",
                                  color=hex_to_hue(c.get("HighlightMinValueColor")) or None,
                                  high_color=hex_to_hue(c.get("HighlightMaxValueColor") or c.get("RangeHighlightColor")),
                                  applies_to="cell", display="always"))
                notes.append(f"column {c['Field']}: min/max/range colouring mapped to a min..max gradient (inferred)")
        if not rules:
            return None
        return OrderedDict(identity_columns=identity, rules=rules)

    def datagrid_cell(self, comp, title, notes, kind):
        b = basics(comp)
        ds = b.get("Data", {}).get("value") if is_ref(b.get("Data"), "data") else None
        if not ds:
            return None
        o = comp.get("options") or {}
        cols = o.get("ColumnsConfiguration") or []
        renames = [f"{c['Field']} AS \"{c['DisplayName']}\"" for c in cols
                   if c.get("Field") and c.get("DisplayName") and c["DisplayName"] != c["Field"]]
        if renames:
            notes.append("display names (alias in SQL): " + ", ".join(renames))
        hidden = [c["Field"] for c in cols if c.get("Hidden")]
        if hidden:
            notes.append("hidden columns (leave out of the SELECT): " + ", ".join(hidden))
        formats, unformatted = [], []
        for c in cols:
            if c.get("Format") in (None, "General") or not c.get("Field") or c.get("Field") == "*":
                continue
            f = self.format_from_kx(c["Field"], {"Format": c.get("Format"), "Precision": c.get("Precision"),
                                                 "Prefix": c.get("Prefix"), "Suffix": c.get("Suffix")}, notes)
            if f and f["kind"]:
                formats.append(f)
            else:
                unformatted.append(f"{c['Field']}={c.get('Format')}/{c.get('Precision')}")
        if formats:
            notes.append("column formats: " + ", ".join(
                f"{f['column']} {f['kind']}" + (f"/{f['decimals']}" if f["decimals"] is not None else "")
                + (" compact" if f["compact"] else "") for f in formats))
        if unformatted:
            notes.append("number/date formats not carried (round or cast in SQL): " + ", ".join(unformatted))
        footers = [f"{c['Field']}:{c['Footer']}" for c in cols if c.get("Footer") not in (None, "None")]
        if footers:
            notes.append("footer aggregates not carried: " + ", ".join(footers))
        if b.get("SortColumn"):
            notes.append(f"sorted by {b['SortColumn']} {b.get('SortOrder', 'ascending')}: add ORDER BY when translating")
        if b.get("EditMode") not in (None, "disabled"):
            notes.append("grid editing (write-back) not carried")
            self.gaps.append(OrderedDict(item="Datagrid edit mode (write-back)", where=title, fallback="read-only table"))
        if o.get("GroupingConfiguration"):
            notes.append("row grouping not carried; use GROUP BY in SQL")
        sel = o.get("Selection") or {}
        click = None
        if is_ref(sel.get("SelectedValue"), "viewstate"):
            click = self.click_for(sel["SelectedValue"], sel.get("SelectedField") or sel.get("RowSelectionColumn"),
                                   notes, "row selection")
            if not click:
                notes.append(f"row selection published to ViewState {sel['SelectedValue']['value']}: no equivalent")
                self.gaps.append(OrderedDict(item="Datagrid selection to ViewState", where=title,
                                             fallback="set the variable by hand"))
        if sel.get("Actions"):
            left = sel["Actions"]
            if click is None:
                click, left = self.click_from_actions(left, notes, "row click")
            if left:
                self.note_actions(left, title)
        hl = self.highlight_from_datagrid(comp, notes) if kind == "Datagrid" else None
        if kind == "Datatable":
            notes.append("pivot attributes (rows, columns, values) move into the translated SQL (PIVOT)")
        refresh = self.refresh_for([ds])
        return self.new_cell(title, self.placeholder(ds, role="table"), mode="run", hl=hl, refresh=refresh,
                             formats=formats, click=click)

    def pie_cell(self, comp, title, notes):
        b = basics(comp)
        ds = b.get("Data", {}).get("value") if is_ref(b.get("Data"), "data") else None
        if not ds:
            return None
        dset = (comp.get("options") or {}).get("DataSet") or {}
        layers = dset.get("Layers") or []
        if len(layers) > 1:
            notes.append(f"{len(layers)} concentric rings; only the first is drawn")
        seg = layers[0].get("Segment") if layers else None
        shape = None
        if (dset.get("DonutRatio") or 0) > 0:
            if self.modern:
                shape = "donut"
            else:
                notes.append("donut hole not carried (pie)")
        click = None
        for k in ("Selected", "Focus"):
            if click is None and is_ref(b.get(k), "viewstate"):
                click = self.click_for(b[k], dset.get("Label"), notes, f"segment {k.lower()}")
        if click is None and (is_ref(b.get("Selected"), "viewstate") or is_ref(b.get("Focus"), "viewstate")):
            notes.append("segment click to ViewState not carried")
            self.gaps.append(OrderedDict(item="Pie selection to ViewState", where=title, fallback="set the variable by hand"))
        if b.get("Actions"):
            left = b["Actions"]
            if click is None:
                click, left = self.click_from_actions(left, notes, "segment click")
            if left:
                self.note_actions(left, title)
        q = self.query_conf("pie", y_columns=[seg] if seg else None,
                            name=(layers[0].get("Display") or None) if layers else None, pie_shape=shape)
        chart = self.chart_conf(x_column=dset.get("Label"), queries=[q])
        return self.new_cell(title, self.placeholder(ds, role="pie"), mode="draw", chart=chart,
                             refresh=self.refresh_for([ds]), kind="chart", click=click)

    def generic_chart_cell(self, comp, title, notes, ctype):
        refs = walk_refs(comp, "data")
        if not refs:
            return None
        if len(refs) > 1:
            notes.append(f"several data sources {refs}; only the first is charted")
        if ctype == "candlestick":
            q = self.query_conf("candlestick", ohlc=OrderedDict(open="open", high="high", low="low", close="close"))
            notes.append("ohlc column names guessed as open/high/low/close (inferred); fix after translation")
        else:
            q = self.query_conf(ctype)
            notes.append("layer schema not documented in kx-skills; drawn as a line of all numeric columns (inferred)")
        chart = self.chart_conf(queries=[q])
        return self.new_cell(title, self.placeholder(refs[0], role=ctype), mode="draw", chart=chart,
                             refresh=self.refresh_for([refs[0]]), kind="chart")

    def text_cell(self, comp, title, notes):
        b = basics(comp)
        tpl = b.get("Template") or ""
        ds = b.get("Data", {}).get("value") if is_ref(b.get("Data"), "data") else None
        vs_in_tpl = [v for v in re.findall(r"\{\{\s*([^#/}][^}]*?)\s*\}\}", tpl)
                     if not v.startswith("this") and v in self.vs_nodes]
        for v in vs_in_tpl:
            self.mark_vs(v)
        if tpl and ds and self.modern:
            cols = []
            for c in re.findall(r"\{\{\s*this\.0\.([A-Za-z_]\w*)\s*\}\}", tpl):
                if c not in cols:
                    cols.append(c)
            if len(cols) == 1:
                caption = html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"\{\{[^}]*\}\}", " ", tpl)))
                caption = re.sub(r"\s+", " ", caption).strip(" :|-") or None
                notes.append(f"single-value KPI: stat panel on column {cols[0]}; template: " + tpl)
                if caption:
                    notes.append(f"template text {caption!r} is not shown: a stat caption comes from a column, so "
                                 "return it as a constant column and map it to caption if it is needed")
                cell = self.panel_cell(title or "KPI", ds, "stat", {"value": cols[0]}, "stat (first row)", notes,
                                       ("sql cell, draw mode, stat panel", "partial"))
                return cell, "partial"
        if tpl and ds:
            notes.append("data-bound Handlebars template shown as a run-mode table of the first row; template: " + tpl)
            cell = self.new_cell(title or "KPI", self.placeholder(ds, role="KPI (first row)"), mode="run",
                                 refresh=self.refresh_for([ds]))
            return cell, "partial"
        if tpl:
            md = tpl
            for v in vs_in_tpl:
                md = re.sub(r"\{\{\s*" + re.escape(v) + r"\s*\}\}", f"`@{self.var_names.get(v, v)}`", md)
            notes.append("ViewState template: markdown cells do not interpolate variables; names shown instead")
            return self.new_cell(title or "Text", html_to_markdown(md), ctype="markdown", kind="markdown"), "partial"
        md = html_to_markdown(b.get("HtmlText") or "")
        if title and not md.startswith("#"):
            md = f"### {title}\n\n{md}" if md else f"### {title}"
        head = re.match(r"#+\s*(.+)", md or "")
        return self.new_cell(title or (head.group(1).strip() if head else "Text"), md or " ",
                             ctype="markdown", kind="markdown"), "direct"

    # ---------------- 10.3 panels for KX components that were gaps on 10.2
    def panel_for(self, comp, kind, title, notes):
        """A panel or custom chart cell for a KX component, or None to fall back to gap_cell."""
        if not self.modern or kind not in PANEL_REGISTRY:
            return None
        b = basics(comp)
        o = comp.get("options") or {}
        equiv = PANEL_REGISTRY[kind]
        ds = b.get("Data", {}).get("value") if is_ref(b.get("Data"), "data") else None
        title = title or kind
        if kind == "Gauge" and ds:
            return self.gauge_panel(comp, b, o, ds, title, notes, equiv)
        if kind == "Heatmap" and ds:
            layer = next((L for L in (o.get("Data") or []) if isinstance(L, dict)), {})
            if len(o.get("Data") or []) > 1:
                notes.append(f"{len(o['Data'])} layers; the treemap draws the first")
            group = o.get("GroupBy") or {}
            path = [c for c in ([group.get("GroupByColumns")] if group.get("UseGroupBy") else []) + [layer.get("Column")]
                    if c]
            pal = o.get("ColorPalette") or {}
            change, formats = None, None
            if pal.get("ColorType") in ("Scaled", "Gradient", "Gradient Percentage") and layer.get("Color"):
                change = layer["Color"]
                formats = [OrderedDict(column=change, kind=None, decimals=None, compact=None, prefix=None,
                                       suffix=None, thresholds=None, base_tone=None, sign_tone=True, visual=None)]
                notes.append(f"KX {pal.get('ColorType')} colouring on {change}: tiles coloured by sign "
                             "(green up, red down) (inferred)")
            elif pal.get("ColorType"):
                notes.append(f"KX {pal.get('ColorType')} colouring not carried; tiles use the group palette")
            if (o.get("NodeLabel") or {}).get("customLabel"):
                notes.append("custom node label template not carried: " + o["NodeLabel"]["customLabel"])
            click = self.click_for(b.get("Selected"), b.get("SelectedAttr") or layer.get("Column"), notes,
                                   "tile selection")
            if b.get("Actions"):
                left = b["Actions"]
                if click is None:
                    click, left = self.click_from_actions(left, notes, "tile click")
                if left:
                    self.note_actions(left, title)
            return self.panel_cell(title, ds, "treemap", {"path": path or None, "value": layer.get("Size"),
                                                          "change": change},
                                   "treemap", notes, equiv, formats=formats, click=click)
        if kind == "Radar" and ds:
            return self.radar_chart(comp, o, ds, title, notes, equiv)
        if kind == "TreeView" and ds:
            return self.tree_chart(b, ds, title, notes, equiv)
        if kind == "Sankey" and ds:
            agg = o.get("AggregateColumn") or b.get("AggregateColumn")
            cols = [c for c in (self.ds_info(ds).get("columns") or []) if c != agg]
            if len(cols) >= 2:
                src, dst = cols[0], cols[1]
                notes.append(f"flow ends {src} -> {dst}: the first two columns of the data source (inferred: KX "
                             "documents no source or target fields)")
            else:
                src, dst = "source", "target"
                notes.append("KX documents no source or target fields: the translation must return the flow ends "
                             "as columns source and target")
            if not agg:
                notes.append("no AggregateColumn: the translation must return the flow size as column value")
            return self.panel_cell(title, ds, "sankey", {"from": src, "to": dst, "value": agg or "value"},
                                   "sankey", notes, equiv)
        if kind == "Sunburst" and ds:
            cols = self.ds_info(ds).get("columns") or []
            if len(cols) >= 2:
                path, value = cols[:-1], cols[-1]
                notes.append(f"rings {path}, sizes from {value}: the data source columns in order, the last one "
                             "numeric (inferred)")
            else:
                path, value = None, None
                notes.append("the data source lists no columns: set path (ring columns, inner first) and value "
                             "after translation")
            click = self.click_for(b.get("Selected"), path[-1] if path else None, notes, "sector selection")
            return self.panel_cell(title, ds, "sunburst", {"path": path, "value": value}, "sunburst", notes,
                                   equiv, click=click)
        if kind == "Graph":
            data = o.get("Data") or {}
            edges = data.get("Edges", {}).get("value") if is_ref(data.get("Edges"), "data") else None
            if not edges:
                return None
            if is_ref(data.get("Nodes"), "data"):
                self.ds_info(data["Nodes"]["value"])["used_by"].append(f"Graph {title} (node labels, not drawn)")
                notes.append(f"node source {data['Nodes']['value']!r} not drawn: nodes are named by their id; "
                             "join the labels into the edges query if they matter")
            if is_ref(b.get("Selected"), "viewstate") or is_ref(b.get("SelectedEdge"), "viewstate"):
                notes.append("node and edge selection not carried: a click on a node has no single column")
                self.gaps.append(OrderedDict(item="Graph selection to ViewState", where=title,
                                             fallback="set the variable by hand"))
            notes.append("edge columns from and to as KX documents; edges are weighted by column weight: return "
                         "1 per edge (or a count) as weight")
            return self.panel_cell(title, edges, "graph", {"from": "from", "to": "to", "value": "weight"},
                                   "graph edges", notes, equiv)
        if kind in ("OfflineMap", "QuadMap"):
            return self.map_panel(comp, kind, o, title, notes, equiv)
        return None

    def gauge_panel(self, comp, b, o, ds, title, notes, equiv):
        ct = b.get("ChartType") or {}
        if not isinstance(ct, dict):
            ct = {}

        def num(v):
            try:
                return float(v)
            except (TypeError, ValueError):
                return None
        if ct.get("_Type") == "Bullet":
            if ct.get("Transposed") is False:
                notes.append("vertical bullet bars drawn horizontal")
            base = hex_to_hue(ct.get("ProgressColor"))
            fmt = self.format_from_kx(ct.get("ProgressData"), o.get("Format"), notes)
            if b.get("HighlightRules"):
                notes.append("bullet background bands not carried; add thresholds to the value format by hand")
            return self.panel_cell(title, ds, "bullet",
                                   {"label": ct.get("AxisData") or None, "value": ct.get("ProgressData") or None,
                                    "target": ct.get("Target") or None},
                                   "bullet", notes, ("sql cell, draw mode, bullet panel", "direct"),
                                   formats=[fmt] if fmt else None, min=num(ct.get("Min")), max=num(ct.get("Max")),
                                   base_color=base)
        col = ct.get("DataColumn") or None
        rules = []
        for r in b.get("HighlightRules") or []:
            v = num(r.get("RuleValue"))
            if v is not None:
                rules.append((v, hex_to_hue(r.get("RuleColor")), r.get("RuleOperation")))
        rules.sort(key=lambda x: x[0])
        thresholds, base_tone = None, None
        if rules:
            # KX: a value below rule i's value takes rule i's colour (kx-gauge "Highlight Rules"). The
            # console: a value at or above a threshold takes its tone, below the first the base tone.
            base_tone = rules[0][1]
            thresholds = [OrderedDict(value=rules[i][0], tone=rules[i + 1][1]) for i in range(len(rules) - 1)]
            top = hex_to_hue(ct.get("Color"))
            if top:
                thresholds.append(OrderedDict(value=rules[-1][0], tone=top))
            thresholds = [t for t in thresholds if t["tone"]] or None
            notes.append("highlight rules became colour bands (format thresholds)"
                         + ("; '<=' rules are approximated: a value equal to the rule value takes the next band"
                            if any(r[2] == "<=" for r in rules) else ""))
            if ct.get("ShowProgress", True):
                notes.append("KX hides the rule colours while ShowProgress is on; the gauge shows them")
        fmt = self.format_from_kx(col, o.get("Format"), notes, thresholds=thresholds, base_tone=base_tone)
        return self.panel_cell(title, ds, "gauge", {"value": col}, "gauge (first row)", notes,
                               ("sql cell, draw mode, gauge panel", "direct"), formats=[fmt] if fmt else None,
                               min=num(ct.get("Min")), max=num(ct.get("Max")), base_color=hex_to_hue(ct.get("Color")))

    def radar_chart(self, comp, o, ds, title, notes, equiv):
        dset = o.get("DataSet") or {}
        axis = dset.get("Radar")
        layers = [L for L in (dset.get("Layers") or []) if isinstance(L, dict)]
        cols = [(L.get("Display") or L.get("Data"), L.get("Data")) for L in layers if isinstance(L.get("Data"), str)]
        if any(not isinstance(L.get("Data"), str) for L in layers):
            notes.append("layers bound to a ViewState are not drawn")
        if not axis or not cols:
            return None
        option = OrderedDict(
            legend=OrderedDict(),
            tooltip=OrderedDict(),
            radar=OrderedDict(indicator={"$rows": OrderedDict(query=0, shape="items", name=axis, value=cols[0][1])}),
            series=[OrderedDict(type="radar", data=[
                OrderedDict(name=name, value={"$rows": OrderedDict(query=0, shape="column", column=col)},
                            areaStyle=OrderedDict(opacity=0.2))   # each area takes its series' palette colour
                for name, col in cols])])
        notes.append(f"custom ECharts radar: one indicator per row of {axis}, one series per layer {[c[1] for c in cols]}; "
                     "indicator ranges are automatic")
        chart = self.chart_conf(custom=json.dumps(option, separators=(",", ":")))
        cell = self.new_cell(title, self.placeholder(ds, role="radar"), mode="draw", chart=chart,
                             refresh=self.refresh_for([ds]), kind="chart")
        cell["_equiv"] = equiv
        return cell

    def tree_chart(self, b, ds, title, notes, equiv):
        """KX TreeView (id/parent rows of any depth) as a custom ECharts tree. The console builds
        nested children from one column per level ($rows shape tree), so the translation returns a
        constant root column and the node labels level by level (TREE_LEVELS by default);
        fill_translations sets the path to the level columns the query returns."""
        nid, parent, text = b.get("NodeId"), b.get("NodeParent"), b.get("NodeText")
        levels = [f"level{i}" for i in range(1, TREE_LEVELS + 1)]
        option = OrderedDict(
            tooltip=OrderedDict(),
            series=[OrderedDict(type="tree", orient="LR", initialTreeDepth=2, roam=True,
                                data={"$rows": OrderedDict(query=0, shape="tree", path=["root"] + levels,
                                                           value="size")})])
        notes.append(f"custom ECharts tree: the translation turns the {nid}/{parent} rows into a constant column "
                     f"root (the tree's top node) and one column per level, level1, level2, ..., holding "
                     f"{text or nid} of the node at that depth (one self-join per level: SQL has no recursive "
                     f"queries, so the depth must be known; {TREE_LEVELS} assumed, fill_translations follows the "
                     "level columns the query returns), and a numeric column size, 1 per row (the console's tree "
                     "needs a value)")
        notes.append("a branch shorter than the deepest one ends in a '(null)' leaf (the console draws null levels)")
        if is_ref(b.get("Selected"), "viewstate") or is_ref(b.get("Opened"), "viewstate"):
            notes.append("node selection and opened nodes not carried: a node at any depth has no single column")
            self.gaps.append(OrderedDict(item="TreeView selection to ViewState", where=title,
                                         fallback="set the variable by hand"))
        if b.get("Checked") or b.get("Template"):
            notes.append("checkboxes and the node template not carried")
        chart = self.chart_conf(custom=json.dumps(option, separators=(",", ":")))
        cell = self.new_cell(title, self.placeholder(ds, role="tree: columns root, " + ", ".join(levels) + ", size"),
                             mode="draw", chart=chart, refresh=self.refresh_for([ds]), kind="chart")
        cell["_equiv"] = equiv
        return cell

    def map_panel(self, comp, kind, o, title, notes, equiv):
        cands = []
        for section, size_key in (("Points", None), ("Circles", "Radius")):
            for L in o.get(section) or []:
                if not isinstance(L, dict) or not is_ref(L.get("DataSource"), "data"):
                    continue
                if kind == "QuadMap" and L.get("Coordinates", "lat/lng") != "lat/lng":
                    notes.append(f"layer {L.get('Name') or ''}: x/y coordinates have no world map equivalent")
                    continue
                if L.get("Latitude") and L.get("Longitude"):
                    cands.append((section, L, size_key))
        if not cands:
            return None
        section, L, size_key = cands[0]
        ds = L["DataSource"]["value"]
        extra = len(cands) - 1
        dropped = [k for k in ("Lines", "Heatmap", "HeatmapGrid", "AnimatedCircles", "ConcentricCircles", "OverLay")
                   if o.get(k) and (not isinstance(o.get(k), dict) or o[k].get("DataSource") or o[k].get("Enabled"))]
        if extra:
            notes.append(f"{extra} more point or circle layer(s) not drawn: one layer per world map panel")
        if dropped:
            notes.append(f"layers {dropped} not drawn")
        notes.append("world map only: no street tiles, satellite view, clustering or custom GeoJSON")
        label = L.get("Label") if (L.get("UseLabel") or (L.get("Labels") or {}).get("UseLabel")) else None
        label = label or L.get("ID") or None
        value = L.get(size_key) if size_key else (L.get("IconScale") or None)
        click, left = self.click_from_actions(L.get("Actions") or [], notes, f"{section[:-1].lower()} click")
        if left:
            self.note_actions(left, title)
        return self.panel_cell(title, ds, "map", {"lat": L["Latitude"], "lon": L["Longitude"], "label": label,
                                                  "value": value or None},
                               f"map {section.lower()}", notes, equiv, click=click, map_mode="points",
                               point_color=hex_to_hue(L.get("Color")) if str(L.get("Color", "")).startswith("#") else None)

    def gap_cell(self, comp, kind, title, notes):
        refs = walk_refs(comp, "data")
        advice = (self.modern and PANEL_ADVICE.get(kind)) or GAP_ADVICE.get(kind, "No notebook equivalent.")
        self.gaps.append(OrderedDict(item=f"{kind} component", where=title or comp.get("id"),
                                     fallback="table cell" if (refs and kind in TABLE_GAPS) else "note cell"))
        if refs and kind in TABLE_GAPS:
            hl = None
            if kind == "Gauge":
                ct = basics(comp).get("ChartType") or {}
                col = ct.get("DataColumn")
                if col:
                    hl = OrderedDict(identity_columns=[], rules=[OrderedDict(
                        kind="value", column=col, enabled=None, display="always", applies_to="cell",
                        color="green", op="between", value=ct.get("Min"), to=ct.get("Max"), threshold=None,
                        unit=None, text=None, steps=None, base_color=None, fill="gradient", high_color="red")])
            if len(refs) > 1:
                notes.append(f"several data sources {refs}; the table shows the first")
            sql = f"-- GAP: KX {kind} has no notebook equivalent. {advice}\n" + self.placeholder(refs[0], role=f"{kind} fallback table")
            return self.new_cell(f"[{kind}] {title}".strip(), sql, mode="run", hl=hl,
                                 refresh=self.refresh_for([refs[0]]))
        body = f"> **Not converted: KX {kind}**{(' ' + chr(34) + title + chr(34)) if title else ''}. {advice}"
        if refs:
            body += "\n>\n> Data sources: " + ", ".join(f"`{r}`" for r in refs) + " (q in the conversion report)."
            for r in refs:
                self.ds_info(r)
        return self.new_cell(f"[{kind}] {title}".strip(), body, ctype="markdown", kind="markdown")

    # ---------------- screen conversion
    def convert(self):
        d = self.d
        screens = d.get("screens") or []
        if not screens:
            die("dashboard has no screens")
        # Pass 1: find referenced ViewStates so variables cover every use.
        for s in screens:
            for w in s.get("widgets") or []:
                for v in walk_refs(w, "viewstate"):
                    self.mark_vs(v)
                self._mark_nested(w)
        for name in self.data:
            for p in (self.data[name].get("_queryParams") or []) + (self.data[name].get("_analyticParams") or []):
                m = re.fullmatch(r"<%(.+?)%>", str(p.get("value", "")).strip())
                if m:
                    self.mark_vs(m.group(1))
        notif = (d.get("notifications") or {}).get("Notifications") or {}
        for v in walk_refs(notif, "viewstate"):
            self.mark_vs(v)
        all_paths = list(self.vs_nodes.keys())
        self.var_names = make_var_names(all_paths)
        variables, var_report = [], []
        for path in all_paths:
            node = self.vs_nodes[path]
            used = path in self.used_vs
            value, vnotes = variable_value(node)
            entry = OrderedDict(kx_path=path, type=node.get("_type"), default=node.get("_default"),
                                rolling=bool(node.get("_rolling")), variable=self.var_names[path] if used else None,
                                value=value if used else None, notes=vnotes if used else ["unreferenced; not emitted"])
            var_report.append(entry)
            if used:
                variables.append(OrderedDict(name=self.var_names[path], value=value))
        for v in self.used_vs:
            if v not in self.vs_nodes and not v.startswith("_settings/"):
                self.warnings.append(f"ViewState {v!r} is referenced but not declared")
        self.var_report = var_report
        self.variables = variables

        notebooks = []
        multi = len(screens) > 1
        for si, s in enumerate(screens):
            label = f"{d.get('name') or 'KX dashboard'} | {s.get('name') or 'Screen'}" if multi else (d.get("name") or "KX dashboard")
            items = self.flatten_screen(s)
            cells = []
            inputs = []
            for it in items:
                kind = it["kind"]
                if kind == "_section":
                    c = self.new_cell(it["section"], f"## {it['section']}", ctype="markdown", kind="section")
                    cells.append((it, c))
                    continue
                w, comp = it["widget"], it["comp"]
                title = title_of(comp)
                notes, cell, fid = [], None, None
                if kind == "ChartGL":
                    cell = self.chartgl_cell(comp, title, notes)
                elif kind in ("Datagrid", "Datatable"):
                    cell = self.datagrid_cell(comp, title, notes, kind)
                elif kind == "PieJS":
                    cell = self.pie_cell(comp, title, notes)
                elif kind == "ChartJS":
                    cell = self.generic_chart_cell(comp, title, notes, "line")
                elif kind == "ChartIQ":
                    cell = self.generic_chart_cell(comp, title, notes, "candlestick")
                elif kind == "Text":
                    cell, fid = self.text_cell(comp, title, notes)
                elif kind in INPUTS:
                    inputs.append((it, kind, comp, title))
                    vs = walk_refs(comp, "viewstate")
                    vl = basics(comp).get("Data")
                    for r in ([vl["value"]] if is_ref(vl, "data") and vl["value"] else []):
                        self.ds_info(r)["used_by"].append(f"{kind} {title or comp.get('id')} (value list)")
                        notes.append(f"value list from data source {r!r}: feeds a typed list variable on newer consoles")
                    b = basics(comp)
                    if b.get("Items"):
                        notes.append("static items: " + ", ".join(str(x.get("Value")) for x in b["Items"]))
                    if b.get("MultiSelect"):
                        notes.append("multi-select: use WHERE col IN @var with a list value")
                    if kind == "PlayBack":
                        notes.append("playback animation not carried; edit the variable to replay a moment (FX @asof pattern)")
                    acts = walk_actions(comp)
                    if acts:
                        self.note_actions(acts, title or kind)
                    self.widgets.append(self.widget_entry(w, comp, kind, it, notes=notes, cell=OrderedDict(
                        variables=[self.var_names.get(v, v) for v in vs], cell="parameters note")))
                    continue
                else:
                    cell = self.panel_for(comp, kind, title, notes)
                    if cell is not None and kind not in ("Heatmap", "OfflineMap", "QuadMap"):
                        acts = walk_actions(comp)   # those three turn a click action into click to filter
                        if acts:
                            self.note_actions(acts, title or kind)
                    if cell is None:
                        cell = self.gap_cell(comp, kind, title, notes)
                        acts = walk_actions(comp)
                        if acts:
                            self.note_actions(acts, title or kind)
                if cell is not None and not cell["name"]:
                    cell["name"] = kind
                if cell is None:
                    notes.append("no data binding; nothing to convert")
                    self.widgets.append(self.widget_entry(w, comp, kind, it, notes=notes, fidelity="none"))
                    continue
                for r in walk_refs(comp, "data"):
                    self.ds_info(r)["used_by"].append(f"{kind} {title or comp.get('id')}")
                cells.append((it, cell))
                self.widgets.append(self.widget_entry(w, comp, kind, it, notes=notes, fidelity=fid, cell=cell))
            if inputs:
                r0 = min(i[0]["row"] for i in inputs)
                first = [i for i in inputs if i[0]["row"] == r0]
                c0 = min(i[0]["col"] for i in first)
                c1 = max(i[0]["col"] + i[0]["colSpan"] for i in first)
                lines = ["**Parameters** (Variables popover):"]
                for it, kind, comp, title in inputs:
                    for v in walk_refs(comp, "viewstate"):
                        node = self.vs_nodes.get(v, {})
                        val = next((x["value"] for x in self.variables if x["name"] == self.var_names.get(v)), "?")
                        lab = basics(comp).get("Label") or title or kind
                        lines.append(f"- `@{self.var_names.get(v, v)}` = `{val}` ({kind} {lab!s}, ViewState `{v}`, {node.get('_type', '?')})")
                pit = dict(row=r0, col=c0, rowSpan=max(2, len(lines)), colSpan=c1 - c0)
                cells.append((pit, self.new_cell("Parameters", "\n".join(lines), ctype="markdown", kind="params")))
            notebooks.append(self.build_notebook(si, s, label, cells))
        # Notifications and popups are dashboard level.
        if notif.get("Enabled") and notif.get("triggers"):
            for t in notif["triggers"]:
                src = (t.get("source") or {}).get("value")
                if src:
                    self.ds_info(src)["used_by"].append("notification trigger")
                self.gaps.append(OrderedDict(item="notification trigger", where=src,
                                             fallback="run-mode table with a newRow highlight rule, watched by a person; or alerting outside the console"))
        if d.get("popups"):
            self.gaps.append(OrderedDict(item=f"{len(d['popups'])} popup(s)", where="dashboard",
                                         fallback="not converted"))
        for name in self.data:
            info = self.ds_info(name)
            if not info["used_by"]:
                info["used_by"].append("(unused by any converted widget)")
        return notebooks

    def _mark_nested(self, w):
        comp = w.get("component") or {}
        for c in comp.get("widgets") or []:
            for v in walk_refs(c, "viewstate"):
                self.mark_vs(v)
            self._mark_nested(c)
        b = basics(comp)
        tpl = b.get("Template") or ""
        for v in re.findall(r"\{\{\s*([^#/}][^}]*?)\s*\}\}", tpl):
            if v in self.vs_nodes:
                self.mark_vs(v)

    def build_notebook(self, si, screen, label, cells):
        row_px = screen.get("rowHeight") or self.d.get("rowHeight") or DEFAULT_ROW_PX
        cells = sorted(cells, key=lambda ic: (ic[0]["row"], ic[0]["col"]))
        out = []
        refreshes = Counter()
        skyline = [0] * NB_COLS   # pack cells top-down in KX order so nothing overlaps
        for idx, (it, c) in enumerate(cells):
            x = clamp(round(it["col"] * NB_COLS / KX_COLS), 0, NB_COLS - 1)
            w = clamp(round(it["colSpan"] * NB_COLS / KX_COLS), 1, NB_COLS - x)
            px = int(it["rowSpan"] * row_px)
            if c["type"] == "markdown":
                c["editor_height"] = clamp(max(MARKDOWN_TITLE_PX if c["_kind"] != "section" else 56, px), 56, MAX_PX)
            elif c["mode"] == "draw":
                cc = c["chart_config"] or {}
                lo = TABLE_MIN_PX if (cc.get("visual") or cc.get("custom_option_json")) else CHART_MIN_PX
                c["result_height"] = clamp(px, lo, MAX_PX)
            else:
                c["result_height"] = clamp(px, TABLE_USABLE_PX, MAX_PX)
            vis = c["editor_height"] if c["type"] == "markdown" else c["result_height"]
            c["_h"] = max(3, round(vis / EXPORT_UNIT_PX))
            y = max(skyline[x:x + w])
            skyline[x:x + w] = [y + c["_h"]] * w
            c["grid"] = OrderedDict(x=x, y=y, w=w)
            if c["type"] == "sql" and c["auto_refresh"]:
                refreshes[c["auto_refresh"]] += 1
            c["_export_id"] = did(self.d.get("id"), screen.get("id"), idx)
            out.append(c)
        default = None
        if refreshes:
            default = sorted(refreshes.items(), key=lambda kv: (-kv[1], refresh_rank(kv[0])))[0][0]
        for c in out:
            if c["type"] == "sql":
                if c["auto_refresh"] == default:
                    c["auto_refresh"] = None          # inherit the notebook default
                elif c["auto_refresh"] is None:
                    c["auto_refresh"] = False if default else None
        apply = OrderedDict(
            buffer_id=None, layout_mode="grid", auto_refresh_default=default if default else False,
            maximized_cell_id=None)
        if self.modern:
            apply["notebook_mode"] = None    # keep the console's mode (edit while translations are filled)
        apply["variables"] = self.variables
        apply["cells"] = [self.emit_cell(c) for c in out]
        if self.modern:
            apply["chart_sync"] = None
        return OrderedDict(index=si + 1, screen=screen.get("name"), screen_id=screen.get("id"), label=label,
                           apply=apply, _cells=out)

    def emit_cell(self, c):
        """The apply_notebook_state cell for the target console: 10.2 has no formats, interactions,
        panels or per-type chart options."""
        cell = OrderedDict((k, v) for k, v in c.items() if not k.startswith("_"))
        if self.modern:
            return cell
        cell.pop("formats", None)
        cell.pop("interactions", None)
        cc = cell.get("chart_config")
        if cc:
            cell["chart_config"] = OrderedDict(
                x_column=cc["x_column"], right_axis=cc["right_axis"],
                queries=[OrderedDict((k, v) for k, v in q.items() if k not in QUERY_MODERN)
                         for q in cc["queries"]])
            cell["chart_config"].move_to_end("right_axis")
        return cell

    # ---------------- export (console import format)
    def export(self, notebooks):
        rows, types = [], None
        for nb in notebooks:
            cells_out = []
            ttypes = OrderedDict()
            layout = []
            ttypes["notebookViewState.cells"] = "arrayNonindexKeys"
            for pos, c in enumerate(nb["_cells"]):
                e = OrderedDict()
                e["id"] = c["_export_id"]
                e["position"] = pos
                e["value"] = c["value"]
                if c["name"]:
                    e["name"] = c["name"]
                if c["type"] == "markdown":
                    e["type"] = "markdown"
                    e["topHeight"] = c["editor_height"]
                    e["topResized"] = True
                    vis = c["editor_height"]
                else:
                    if c["mode"] == "draw":
                        e["mode"] = "draw"
                        e["chartConfig"] = self.export_chart(c["chart_config"], self.modern)
                        ttypes[f"notebookViewState.cells.{pos}.chartConfig.queries"] = "arrayNonindexKeys"
                        for qi, q in enumerate(e["chartConfig"]["queries"]):
                            if "yColumns" in q:
                                ttypes[f"notebookViewState.cells.{pos}.chartConfig.queries.{qi}.yColumns"] = "arrayNonindexKeys"
                        for k in ("visual", "custom"):
                            if k in e["chartConfig"]:
                                tag_arrays(e["chartConfig"][k], f"notebookViewState.cells.{pos}.chartConfig.{k}", ttypes)
                    if self.modern and c.get("highlight_config"):
                        e["highlightConfig"] = export_highlight(c["highlight_config"], c["_export_id"])
                        tag_arrays(e["highlightConfig"], f"notebookViewState.cells.{pos}.highlightConfig", ttypes)
                    if self.modern and c.get("formats"):
                        e["formats"] = export_formats(c["formats"])
                        tag_arrays(e["formats"], f"notebookViewState.cells.{pos}.formats", ttypes)
                    if self.modern and c.get("interactions"):
                        e["interactions"] = OrderedDict(click=OrderedDict(
                            (k, v) for k, v in c["interactions"]["click"].items() if v is not None))
                    ar = c["auto_refresh"]
                    if ar is not None:
                        e["autoRefresh"] = ar
                    e["paneView"] = "result"
                    e["topHeight"] = EXPORT_TOP_PX
                    e["bottomHeight"] = c["result_height"]
                    e["topResized"] = False
                    e["bottomResized"] = True
                    vis = c["result_height"]
                e["result"] = 0
                e["lastRunStatus"] = 0
                e["lastRunError"] = 0
                undef = ["result", "lastRunStatus", "lastRunError"]
                if self.modern and c["type"] == "sql" and c["mode"] == "run":
                    # The 10.3 console runs an imported table cell on first open only when the
                    # export marks it as having shown a result (questdb/ui
                    # src/utils/notebooks/importRunPlan.ts, cellsShowingResults), and only when
                    # it is read-only; without the marker it opens as bare SQL.
                    e["lastRunStatus"] = "success"
                    undef.remove("lastRunStatus")
                for k in undef:
                    ttypes[f"notebookViewState.cells.{pos}.{k}"] = "undef"
                cells_out.append(e)
                g = c["grid"]
                layout.append(OrderedDict(i=e["id"], x=g["x"], y=g["y"], w=g["w"], h=c["_h"]))
            ttypes["notebookViewState.focusedCellId"] = "undef"
            ttypes["notebookViewState.maximizedCellId"] = "undef"
            ttypes["notebookViewState.settings.layout"] = "arrayNonindexKeys"
            ttypes["notebookViewState.settings.variables"] = "arrayNonindexKeys"
            ar_default = nb["apply"]["auto_refresh_default"]
            settings = OrderedDict(layoutMode="grid", layout=layout,
                                   variables=[OrderedDict(name=v["name"], value=v["value"]) for v in self.variables])
            settings["autoRefreshDefault"] = ar_default if ar_default else False
            row = OrderedDict(label=nb["label"], value="", position=900 + nb["index"],
                              notebookViewState=OrderedDict(cells=cells_out, focusedCellId=0, maximizedCellId=0,
                                                            settings=settings),
                              id=900000 + nb["index"])
            row["$types"] = ttypes
            rows.append(row)
        return OrderedDict(formatName="dexie", formatVersion=1, data=OrderedDict(
            databaseName="web-console", databaseVersion=9,
            tables=[OrderedDict(name="buffers", schema="++id,label,position,archived,archivedAt", rowCount=len(rows))],
            data=[OrderedDict(tableName="buffers", inbound=True, rows=rows)]))

    @staticmethod
    def export_chart(cc, modern=False):
        """chartConfig as the console stores it (camelCase; the 10.3 fields follow ChartConfig and
        VisualConfig in questdb/ui src/scenes/Editor/Notebook/CellChart/chartTypes.ts)."""
        # ChartConfig.xColumn is `string | null` and always present in the console's own state
        out = OrderedDict(xColumn=cc["x_column"]) if (cc.get("x_column") or modern) else OrderedDict()
        qs = []
        for q in cc["queries"]:
            e = OrderedDict(type=q["type"])
            if q["type"] == "candlestick":
                e["yColumns"] = []
                e["ohlc"] = q["ohlc"]
            else:
                # inferred: [] stands for "no explicit columns" as in the candlestick example
                e["yColumns"] = q["y_columns"] if q["y_columns"] is not None else []
            if q.get("partition_by_column"):
                e["partitionByColumn"] = q["partition_by_column"]
            if q.get("axis"):
                e["axis"] = q["axis"]
            if q.get("name"):
                e["name"] = q["name"]
            if modern and q.get("pie_shape"):
                e["pieShape"] = q["pie_shape"]
            if modern and q.get("scatter"):
                e["scatter"] = OrderedDict((k, v) for k, v in q["scatter"].items() if v is not None)
            qs.append(e)
        out["queries"] = qs
        ra = cc.get("right_axis")
        if ra:
            out["rightAxis"] = OrderedDict((k, v) for k, v in ra.items() if v is not None)
        if not modern:
            return out
        la = cc.get("left_axis")
        if la:
            out["leftAxis"] = OrderedDict((k, v) for k, v in la.items() if v is not None)
        if cc.get("horizontal"):
            out["horizontal"] = True
        v = cc.get("visual")
        if v:
            ev = OrderedDict(type=v["type"])
            cols = OrderedDict((k, c) for k, c in v["columns"].items() if c is not None)
            if cols:
                ev["columns"] = cols
            for k in ("min", "max", "source", "price_interval", "map_mode", "color_scale", "point_color",
                      "base_color", "animate_digits"):
                if v.get(k) is not None:
                    ev[re.sub(r"_(\w)", lambda m: m.group(1).upper(), k)] = v[k]
            out["visual"] = ev
        if cc.get("custom_option_json"):
            out["custom"] = OrderedDict(option=json.loads(cc["custom_option_json"], object_pairs_hook=OrderedDict))
        return out

    # ---------------- report
    def report(self, notebooks):
        r = OrderedDict()
        r["source"] = OrderedDict(file=self.source_name, dashboard_id=self.d.get("id"), name=self.d.get("name"),
                                  version=self.d.get("version"),
                                  screens=[s.get("name") for s in self.d.get("screens") or []])
        r["notebooks"] = [OrderedDict(index=nb["index"], screen=nb["screen"], label=nb["label"],
                                      cells=len(nb["apply"]["cells"]),
                                      auto_refresh_default=nb["apply"]["auto_refresh_default"])
                          for nb in notebooks]
        widgets = []
        for w in self.widgets:
            e = OrderedDict((k, v) for k, v in w.items() if k != "notebook_cell")
            c = w.get("notebook_cell")
            if isinstance(c, dict) and "type" in c:
                e["notebook_cell"] = OrderedDict(
                    name=c.get("name"), type=c["type"], mode=c.get("mode"),
                    chart_types=chart_types(c.get("chart_config")),
                    grid=c.get("grid"), auto_refresh=c.get("auto_refresh"),
                    highlight_rules=len((c.get("highlight_config") or {}).get("rules") or []) or None)
            else:
                e["notebook_cell"] = c
            widgets.append(e)
        r["widgets"] = widgets
        r["data_sources"] = list(self.ds_report.values())
        r["variables"] = self.var_report
        r["gaps"] = self.gaps
        r["warnings"] = self.warnings
        r["summary"] = OrderedDict(
            widgets=len(widgets),
            fidelity=dict(Counter(w["fidelity"] for w in widgets)),
            data_sources=len(self.ds_report),
            to_translate=sum(1 for i in self.ds_report.values() if i.get("translate")),
            variables=len(self.variables), gaps=len(self.gaps))
        return r


HUE_TOKENS = {"blue": "dataSeries9", "red": "dataNegative", "amber": "dataSeries3", "purple": "dataSeries6",
              "olive": "dataSeries10", "pink": "dataSeries8", "green": "dataPositive", "orange": "dataSeries5",
              "teal": "dataSeries2", "lime": "dataSeries4"}   # questdb/ui src/theme/chartPalette.ts


def export_highlight(hc, seed):
    """Highlight rules as the console stores them (questdb/ui
    src/components/ResultGrid/highlight/types.ts), converted from the
    apply_notebook_state shape the way src/utils/tools/highlightConfigWire.ts does."""
    def tok(hue, default):
        return HUE_TOKENS.get(hue, default) if hue else default

    def rid(*parts):
        return did(seed, *parts)
    rules = []
    for i, r in enumerate(hc.get("rules") or []):
        kind = r["kind"]
        display = r.get("display") or ("temporary" if kind in ("previous", "newRow") else "always")
        color = tok(r.get("color"), "dataSeries2")
        if kind == "newRow":
            rules.append(OrderedDict(id=rid(i), enabled=r.get("enabled") is not False, kind="newRow",
                                     display=display, color=color))
            continue
        e = OrderedDict(id=rid(i), enabled=r.get("enabled") is not False,
                        target=(OrderedDict(kind="column", name=r["column"]) if r.get("column")
                                else OrderedDict(kind="allNumeric")),
                        kind=kind, appliesTo=r.get("applies_to") or "cell", display=display)
        op = r.get("op")
        if kind == "previous":
            e["color"] = color
            e["condition"] = (OrderedDict(op="changedBy", threshold=r.get("threshold"), unit=r.get("unit") or "percent")
                              if op == "changedBy" else OrderedDict(op=op))
        elif kind == "value":
            e["color"] = color
            if op == "isNull":
                cond = OrderedDict(op="isNull")
            elif op == "contains":
                cond = OrderedDict(op="contains", text=r.get("text"))
            elif op == "matches":
                cond = OrderedDict(op="matches", pattern=r.get("text"))
            elif op == "between":
                fill = (OrderedDict(kind="gradient", highColor=tok(r.get("high_color"), "dataPositive"))
                        if r.get("fill") == "gradient" else OrderedDict(kind="solid"))
                cond = OrderedDict(op="between", **{"from": r.get("value")}, to=r.get("to"), fill=fill)
            else:
                cond = OrderedDict(op=op, value=r.get("value"))
            e["condition"] = cond
        elif kind == "steps":
            e["steps"] = [OrderedDict(id=rid(i, j), **{"from": s["from"]}, color=tok(s["color"], "dataSeries3"))
                          for j, s in enumerate(r.get("steps") or [])]
            e["baseColor"] = tok(r.get("base_color"), "dataSeries3")
        rules.append(e)
    return OrderedDict(identityColumns=hc.get("identity_columns"), rules=rules)


def export_formats(formats):
    """Cell formats as the console stores them: a map column -> ColumnFormat, camelCase
    (questdb/ui src/utils/formats/columnFormat.ts)."""
    out = OrderedDict()
    for f in formats:
        e = OrderedDict()
        for k, ek in (("kind", "kind"), ("decimals", "decimals"), ("compact", "compact"), ("prefix", "prefix"),
                      ("suffix", "suffix"), ("thresholds", "thresholds"), ("base_tone", "baseTone"),
                      ("sign_tone", "signTone"), ("visual", "visual")):
            if f.get(k) is not None:
                e[ek] = f[k]
        out[f["column"]] = e
    return out


def tag_arrays(obj, prefix, ttypes):
    """Dexie export-import tags every array path in $types (as the example exports do)."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            tag_arrays(v, f"{prefix}.{k}", ttypes)
    elif isinstance(obj, list):
        ttypes[prefix] = "arrayNonindexKeys"
        for i, v in enumerate(obj):
            tag_arrays(v, f"{prefix}.{i}", ttypes)


def chart_types(cc):
    """What a draw cell shows, for the report: preset types, the panel or the custom chart."""
    if not cc:
        return None
    if cc.get("visual"):
        return [cc["visual"]["type"] + " panel"]
    if cc.get("custom_option_json"):
        return ["custom ECharts"]
    return [q["type"] for q in cc.get("queries") or [] if q] or None


def md_cell(v):
    return str(v if v is not None else "").replace("|", "\\|").replace("\n", " ")


def report_markdown(r):
    L = []
    s = r["source"]
    L.append(f"# Conversion report: {s['name']}")
    L.append("")
    L.append(f"Source `{s['file']}`, dashboard id `{s['dashboard_id']}`, KX version {s['version']}. "
             "Generated by `dashboards/convert.py`; q is not translated: every data source below is a "
             f"`{TODO}` placeholder in its cell.")
    L.append("")
    sm = r["summary"]
    L.append(f"Widgets {sm['widgets']} (fidelity {', '.join(f'{k} {v}' for k, v in sorted(sm['fidelity'].items()))}), "
             f"data sources {sm['data_sources']} ({sm['to_translate']} to translate), variables {sm['variables']}, "
             f"gaps {sm['gaps']}.")
    L.append("")
    L.append("## Notebooks")
    L.append("")
    L.append("| # | Screen | Tab label | Cells | Default refresh |")
    L.append("|---|---|---|---|---|")
    for nb in r["notebooks"]:
        L.append(f"| {nb['index']} | {md_cell(nb['screen'])} | {md_cell(nb['label'])} | {nb['cells']} | {nb['auto_refresh_default']} |")
    L.append("")
    L.append("## Widgets")
    L.append("")
    L.append("| KX component | Title | KX layout (r,c,rs,cs) | Notebook | Grid (x,y,w) | Fidelity | Data sources |")
    L.append("|---|---|---|---|---|---|---|")
    for w in r["widgets"]:
        lay = w["kx_layout"]
        c = w.get("notebook_cell") or {}
        if "type" in c:
            nbk = c["type"] + (f" {c['mode']}" if c.get("mode") else "")
            if c.get("chart_types"):
                nbk += " (" + ", ".join(c["chart_types"]) + ")"
            g = c.get("grid") or {}
            grid = f"{g.get('x')},{g.get('y')},{g.get('w')}" if g else ""
        elif "variables" in c:
            nbk = "variable " + ", ".join("@" + v for v in c["variables"])
            grid = "params cell"
        else:
            nbk, grid = w["notebook_equivalent"], ""
        L.append(f"| {w['kx_component']} | {md_cell(w['title'])} | {lay.get('row')},{lay.get('column')},"
                 f"{lay.get('rowSpan')},{lay.get('colSpan')} | {nbk} | {grid} | {w['fidelity']} | "
                 f"{', '.join(w['data_sources'])} |")
    L.append("")
    for w in r["widgets"]:
        if w["notes"]:
            L.append(f"- **{w['kx_component']} {w['title'] or w['component_id']}**: " + "; ".join(w["notes"]))
    L.append("")
    L.append("## Data sources")
    L.append("")
    for d in r["data_sources"]:
        sub = d.get("subscription")
        if sub == "polling":
            sub = f"polling {d.get('interval_s')}s"
        L.append(f"### `{d['name']}`")
        L.append("")
        L.append(f"- Type: {d.get('data_type')}, {sub}, connection `{d.get('connection', '')}`")
        L.append(f"- Used by: {', '.join(d.get('used_by') or [])}")
        if d.get("columns"):
            L.append(f"- Columns: {', '.join(d['columns'])}")
        for p in d.get("params") or []:
            src = f"ViewState `{p['viewstate']}`" if "viewstate" in p else f"literal `{p.get('literal')}`"
            L.append(f"- Param `{p['name']}` ({p['type']}) from {src}")
        for n in d.get("notes") or []:
            L.append(f"- Note: {n}")
        L.append("")
        L.append(f"```{'q' if (d.get('language') or '').startswith('q') else ''}")
        L.append(d.get("source_text") or "")
        L.append("```")
        L.append("")
    L.append("## Variables")
    L.append("")
    L.append("| KX ViewState | Type | Default | Variable | Value | Notes |")
    L.append("|---|---|---|---|---|---|")
    for v in r["variables"]:
        L.append(f"| `{v['kx_path']}` | {v['type']}{' (rolling)' if v['rolling'] else ''} | `{v['default']}` | "
                 f"{('@' + v['variable']) if v['variable'] else ''} | {('`' + v['value'] + '`') if v['value'] else ''} | "
                 f"{md_cell('; '.join(v['notes']))} |")
    L.append("")
    L.append("## Gaps")
    L.append("")
    L.append("| Item | Where | Fallback |")
    L.append("|---|---|---|")
    for g in r["gaps"]:
        L.append(f"| {md_cell(g['item'])} | {md_cell(g['where'])} | {md_cell(g['fallback'])} |")
    if r["warnings"]:
        L.append("")
        L.append("## Warnings")
        L.append("")
        for w in r["warnings"]:
            L.append(f"- {w}")
    L.append("")
    return "\n".join(L)


# ---------------------------------------------------------------- --check
APPLY_TOP = {"buffer_id", "layout_mode", "auto_refresh_default", "maximized_cell_id", "variables", "cells"}
APPLY_CELL = {"id", "name", "value", "preserve_value", "type", "mode", "auto_refresh", "editor_height",
              "result_height", "view", "chart_config", "grid", "highlight_config"}
APPLY_QUERY = {"type", "y_columns", "ohlc", "partition_by_column", "axis", "enabled", "name"}
APPLY_RULE = {"kind", "column", "enabled", "display", "applies_to", "color", "op", "value", "to", "threshold",
              "unit", "text", "steps", "base_color", "fill", "high_color"}
REFRESH_RE = re.compile(r"^[1-9][0-9]*(ms|s|m)$")


MODERN_TOP = APPLY_TOP | {"notebook_mode", "chart_sync"}
MODERN_CELL = APPLY_CELL | {"formats", "interactions"}
MODERN_CHART = {"x_column", "queries", "right_axis", "visual", "custom_option_json", "horizontal",
                "scatter_color_scales", "references", "single_query"}
MODERN_CHART_OPTIONAL = {"left_axis", "fit_x_axis_to_data"}
MODERN_QUERY = APPLY_QUERY | set(QUERY_MODERN)
MODERN_CHART_TYPES = CHART_TYPES + ["heatmap", "band", "rangeBar", "boxplot", "events"]
FORMAT_KEYS = {"column", "kind", "decimals", "compact", "prefix", "suffix", "thresholds", "base_tone",
               "sign_tone", "visual"}


def check_modern_cell(c, cw, variables, err):
    """The 10.3 parts of a cell: panel, custom chart, formats, click (transcribed from
    apply_notebook_state in questdb/ui src/consts/shared-definitions.json)."""
    cc = c["chart_config"]
    if cc:
        v = cc.get("visual")
        if v is not None:
            if set(v) != {"type", "columns"} | set(VISUAL_OPTIONS):
                err(f"{cw}: visual keys {sorted(set(v) ^ ({'type', 'columns'} | set(VISUAL_OPTIONS)))}")
            elif v["type"] not in VISUAL_TYPES:
                err(f"{cw}: visual type {v['type']!r}")
            else:
                cols = v["columns"] or {}
                if set(cols) != set(VISUAL_ROLES):
                    err(f"{cw}: visual column roles {sorted(set(cols) ^ set(VISUAL_ROLES))}")
                for r, col in cols.items():
                    if r == "path":
                        if col is not None and not (isinstance(col, list) and col and all(isinstance(x, str) for x in col)):
                            err(f"{cw}: visual path must be a list of column names")
                    elif col is not None and not isinstance(col, str):
                        err(f"{cw}: visual role {r} must name a column")
                for k in ("color_scale", "point_color", "base_color"):
                    if v[k] is not None and v[k] not in HUES:
                        err(f"{cw}: visual {k} {v[k]!r}")
                if v["map_mode"] not in ("countries", "points", None):
                    err(f"{cw}: visual map_mode")
                for k in ("min", "max"):
                    if v[k] is not None and not isinstance(v[k], (int, float)):
                        err(f"{cw}: visual {k}")
                if v["type"] in ("bullet", "planTree") and c.get("interactions"):
                    err(f"{cw}: {v['type']} panels take no click binding")
        if cc.get("custom_option_json") is not None:
            try:
                opt = json.loads(cc["custom_option_json"])
                if not isinstance(opt, dict):
                    err(f"{cw}: custom_option_json must be an object")
            except ValueError:
                err(f"{cw}: custom_option_json is not JSON")
        if cc.get("visual") and cc.get("custom_option_json"):
            err(f"{cw}: a cell shows a panel or a custom chart, not both")
        if cc.get("horizontal") and any(q and q["type"] not in ("bar", "stackedBar", "rangeBar") for q in cc["queries"]):
            err(f"{cw}: horizontal applies to bar charts only")
        for k in ("left_axis", "right_axis"):
            if cc.get(k) is not None and set(cc[k]) != {"name", "min", "max"}:
                err(f"{cw}: {k} keys")
    for f in c.get("formats") or []:
        if set(f) != FORMAT_KEYS:
            err(f"{cw}: format keys {sorted(set(f) ^ FORMAT_KEYS)}")
            continue
        if f["kind"] not in FORMAT_KINDS + [None]:
            err(f"{cw}: format kind {f['kind']!r}")
        if f["base_tone"] is not None and f["base_tone"] not in TONES:
            err(f"{cw}: format base_tone {f['base_tone']!r}")
        for t in f["thresholds"] or []:
            if set(t) != {"value", "tone"} or not isinstance(t["value"], (int, float)) or t["tone"] not in TONES:
                err(f"{cw}: threshold {t}")
        for k in ("prefix", "suffix"):
            if f[k] is not None and len(f[k]) > 16:
                err(f"{cw}: format {k} longer than 16")
    it = c.get("interactions")
    if it is not None:
        click = it.get("click") if set(it) == {"click"} else None
        if click is None or set(click) != {"variable", "column"}:
            err(f"{cw}: interactions must be {{click: {{variable, column}}}}")
        elif click["variable"].lower() not in variables:
            err(f"{cw}: click sets @{click['variable']}, which is not a notebook variable")


def check_apply(a, where, errors, modern=True):
    """Assert the payload matches the apply_notebook_state input schema (transcribed from the MCP tool:
    the 10.3 console's when modern, else the 10.2 console's)."""
    def err(msg):
        errors.append(f"{where}: {msg}")
    top, cell_keys = (MODERN_TOP, MODERN_CELL) if modern else (APPLY_TOP, APPLY_CELL)
    qkeys, ctypes = (MODERN_QUERY, MODERN_CHART_TYPES) if modern else (APPLY_QUERY, CHART_TYPES)
    if set(a) != top:
        err(f"top-level keys {sorted(set(a) ^ top)} differ")
    if modern:
        if a.get("notebook_mode") not in ("edit", "preview", None):
            err("notebook_mode")
        cs = a.get("chart_sync")
        if cs is not None and (set(cs) != {"crosshair", "zoom"} or cs["crosshair"] not in ("off", "line", "tooltip", None)):
            err("chart_sync")
    if a.get("buffer_id") is not None and not isinstance(a.get("buffer_id"), (int, float)):
        err("buffer_id must be a number (null here, to be filled from create_notebook)")
    if a.get("layout_mode") not in ("list", "grid", None):
        err("layout_mode")

    def refresh_ok(v):
        return v is None or isinstance(v, bool) or (isinstance(v, str) and REFRESH_RE.match(v))
    if not refresh_ok(a.get("auto_refresh_default")):
        err("auto_refresh_default")
    names = set()
    for v in a.get("variables") or []:
        if set(v) != {"name", "value"} or not isinstance(v["name"], str) or not isinstance(v["value"], str):
            err(f"variable {v}")
            continue
        if v["name"].startswith("@") or v["name"].lower() in names or v["name"].lower() in RESERVED_VARS:
            err(f"variable name {v['name']!r}")
        names.add(v["name"].lower())
    for i, c in enumerate(a.get("cells") or []):
        cw = f"cell {i} ({c.get('name')})"
        if set(c) != cell_keys:
            err(f"{cw}: keys {sorted(set(c) ^ cell_keys)} differ")
            continue
        if modern:
            check_modern_cell(c, cw, names, err)
        if (c["value"] is None) == (c["preserve_value"] is not True):
            err(f"{cw}: exactly one of value / preserve_value")
        if c["type"] not in ("sql", "markdown", None):
            err(f"{cw}: type")
        if c["mode"] not in ("run", "draw", None):
            err(f"{cw}: mode")
        if c["view"] not in ("editor", "result", "editor_result", None):
            err(f"{cw}: view")
        if c["name"] is not None and (not isinstance(c["name"], str) or len(c["name"]) > 100):
            err(f"{cw}: name")
        if not refresh_ok(c["auto_refresh"]):
            err(f"{cw}: auto_refresh {c['auto_refresh']!r}")
        g = c["grid"]
        if g is not None:
            if set(g) != {"x", "y", "w"} or not all(isinstance(g[k], int) for k in g):
                err(f"{cw}: grid shape")
            elif not (0 <= g["x"] <= 11 and 1 <= g["w"] <= 12 and g["y"] >= 0 and g["x"] + g["w"] <= 12):
                err(f"{cw}: grid bounds {g}")
        eh, rh = c["editor_height"], c["result_height"]
        if isinstance(eh, (int, float)) and not (56 <= eh <= MAX_PX):
            err(f"{cw}: editor_height")
        if c["type"] == "markdown":
            if c["mode"] is not None or c["chart_config"] is not None:
                err(f"{cw}: markdown cells need mode and chart_config null")
            if rh is not None or c["view"] is not None:
                err(f"{cw}: markdown cells keep result_height and view null")
            if c["highlight_config"] is not None:
                err(f"{cw}: markdown highlight_config")
            continue
        if isinstance(rh, (int, float)):
            panel = modern and c["chart_config"] and (c["chart_config"].get("visual")
                                                      or c["chart_config"].get("custom_option_json"))
            lo = CHART_MIN_PX if c["mode"] == "draw" and not panel else TABLE_MIN_PX
            if not (lo <= rh <= MAX_PX):
                err(f"{cw}: result_height {rh} outside {lo}..{MAX_PX}")
        if c["mode"] == "draw":
            cc = c["chart_config"]
            ok = cc and (set(cc) - MODERN_CHART_OPTIONAL == MODERN_CHART if modern
                         else set(cc) == {"x_column", "queries", "right_axis"})
            if not ok:
                err(f"{cw}: chart_config keys")
                continue
            stmts = split_statements(c["value"] or "")
            panel = modern and (cc.get("visual") or cc.get("custom_option_json"))
            if not (panel and not cc["queries"]) and len(cc["queries"] or []) != len(stmts):
                err(f"{cw}: {len(cc['queries'] or [])} chart queries for {len(stmts)} statements")
            for q in cc["queries"] or []:
                if q is None:
                    continue
                if set(q) != qkeys:
                    err(f"{cw}: query keys {sorted(set(q) ^ qkeys)}")
                if q["type"] not in ctypes:
                    err(f"{cw}: chart type {q['type']}")
                if modern and q.get("pie_shape") not in ("pie", "donut", "halfDonut", None):
                    err(f"{cw}: pie_shape")
                if q["type"] == "candlestick" and not (q["ohlc"] and set(q["ohlc"]) == {"open", "high", "low", "close"}):
                    err(f"{cw}: candlestick needs ohlc")
                if q["axis"] not in ("left", "right", None):
                    err(f"{cw}: axis")
            if len(cc["queries"] or []) > 1 and any(q and q["type"] in SINGLE_QUERY_TYPES for q in cc["queries"]):
                err(f"{cw}: pie/scatter/stackedBar only render single-query")
            ra = cc["right_axis"]
            if ra is not None and set(ra) != {"name", "min", "max"}:
                err(f"{cw}: right_axis keys")
        elif c["chart_config"] is not None:
            err(f"{cw}: chart_config on a non-draw cell")
        hc = c["highlight_config"]
        if hc is not None:
            if set(hc) != {"identity_columns", "rules"}:
                err(f"{cw}: highlight_config keys")
                continue
            for rr in hc["rules"]:
                if set(rr) != APPLY_RULE:
                    err(f"{cw}: rule keys {sorted(set(rr) ^ APPLY_RULE)}")
                if rr["kind"] not in ("previous", "value", "steps", "newRow"):
                    err(f"{cw}: rule kind")
                for k in ("color", "base_color", "high_color"):
                    if rr[k] is not None and rr[k] not in HUES:
                        err(f"{cw}: rule {k} {rr[k]!r}")
                if rr["kind"] == "previous" and not hc["identity_columns"]:
                    errors.append(f"WARNING {cw}: previous rule without identity_columns never matches")


def shape_index(obj, path, idx):
    """Map normalised path -> {'types': set, 'keys': [set per instance]} for every node."""
    node = idx.setdefault(path, {"types": set(), "keys": []})
    if isinstance(obj, dict):
        node["types"].add("object")
        node["keys"].append(set(obj))
        for k, v in obj.items():
            if k == "$types":
                continue
            shape_index(v, f"{path}.{k}", idx)
    elif isinstance(obj, list):
        node["types"].add("array")
        for v in obj:
            shape_index(v, f"{path}[]", idx)
    else:
        node["types"].add({bool: "boolean", int: "number", float: "number", str: "string",
                           type(None): "null"}[type(obj)])
    return idx


# Documented deviations from the example exports. autoRefresh: the examples only hold
# interval strings, but a static KX source needs refresh off while the notebook default
# polls; apply_notebook_state accepts false for that, and we assume (unverified) that the
# console stores the same boolean in its export.
EXPORT_TYPE_EXCEPTIONS = {
    "$.data.data[].rows[].notebookViewState.cells[].autoRefresh": {"boolean"},
    "$.data.data[].rows[].notebookViewState.settings.autoRefreshDefault": {"boolean"},
}


# Fields the 10.3 console stores that the example exports (made before it) do not show; names from
# questdb/ui src/store/notebook.ts, CellChart/chartTypes.ts and utils/formats/columnFormat.ts.
CELLS = "$.data.data[].rows[].notebookViewState.cells[]"
MODERN_EXPORT_KEYS = {
    CELLS: {"formats", "interactions", "highlightConfig"},
    CELLS + ".chartConfig": {"visual", "custom", "horizontal", "leftAxis"},
    CELLS + ".chartConfig.queries[]": {"pieShape", "scatter"},
}
MODERN_EXPORT_SUBTREES = [CELLS + ".formats", CELLS + ".interactions", CELLS + ".highlightConfig",
                          CELLS + ".chartConfig.visual",
                          CELLS + ".chartConfig.custom", CELLS + ".chartConfig.horizontal",
                          CELLS + ".chartConfig.leftAxis", CELLS + ".chartConfig.queries[].pieShape",
                          CELLS + ".chartConfig.queries[].scatter"]


def check_export(exp, examples_dir, errors, modern=True):
    files = sorted(f for f in os.listdir(examples_dir) if f.endswith(".json"))
    if not files:
        errors.append(f"no example notebooks in {examples_dir}")
        return
    ref = {}
    for f in files:
        with open(os.path.join(examples_dir, f), encoding="utf-8") as fh:
            shape_index(json.load(fh), "$", ref)
    ours = shape_index(exp, "$", {})
    # Paths under these keys are free-form content keyed by data, not schema.
    for path, node in ours.items():
        if modern and any(path == p or path.startswith(p + ".") or path.startswith(p + "[")
                          for p in MODERN_EXPORT_SUBTREES):
            continue
        if path not in ref:
            errors.append(f"export: path {path} not present in the example notebooks")
            continue
        bad = node["types"] - ref[path]["types"] - EXPORT_TYPE_EXCEPTIONS.get(path, set())
        if modern and path == CELLS + ".chartConfig.xColumn":
            bad -= {"null"}   # panels and custom charts have no x column (ChartConfig.xColumn: string | null)
        if modern and path == CELLS + ".lastRunStatus":
            bad -= {"string"}   # the run marker of table cells (RunStatus, src/store/notebook.ts)
        if bad:
            errors.append(f"export: {path} has types {sorted(bad)}, examples have {sorted(ref[path]['types'])}")
        if node["keys"]:
            allowed = set().union(*ref[path]["keys"]) if ref[path]["keys"] else set()
            required = set.intersection(*ref[path]["keys"]) if ref[path]["keys"] else set()
            if modern:
                allowed = allowed | MODERN_EXPORT_KEYS.get(path, set())
            for ks in node["keys"]:
                extra = ks - allowed
                if extra:
                    errors.append(f"export: {path} has keys {sorted(extra)} absent from the examples")
                # cells differ by kind (markdown vs sql), so only demand keys every example cell has
                missing = required - ks
                if missing:
                    errors.append(f"export: {path} lacks keys {sorted(missing)} that every example has")
    for row in exp["data"]["data"][0]["rows"]:
        nvs = row["notebookViewState"]
        ids = [c["id"] for c in nvs["cells"]]
        if sorted(ids) != sorted(l["i"] for l in nvs["settings"]["layout"]):
            errors.append(f"export {row['label']}: layout ids do not match cell ids")
        for k, v in row["$types"].items():
            if v not in ("undef", "arrayNonindexKeys"):
                errors.append(f"export {row['label']}: $types value {v}")
            cur = row
            for part in k.split("."):
                if isinstance(cur, list):
                    cur = cur[int(part)] if part.isdigit() and int(part) < len(cur) else None
                elif isinstance(cur, dict):
                    cur = cur.get(part)
                if cur is None:
                    break
            if cur is None and v != "undef":
                errors.append(f"export {row['label']}: $types path {k} does not exist")
    if exp["data"]["tables"][0]["rowCount"] != len(exp["data"]["data"][0]["rows"]):
        errors.append("export: rowCount mismatch")


def check_invariants(conv, notebooks, report, errors):
    """q must stay verbatim and untranslated."""
    for nb in notebooks:
        for c in nb["apply"]["cells"]:
            if c["type"] == "sql":
                stmts = split_statements(c["value"])
                for s in stmts:
                    if TODO not in s:
                        errors.append(f"{nb['label']} / {c['name']}: statement without {TODO}")
    for d in report["data_sources"]:
        src = conv.data.get(d["name"])
        if src is None:
            continue
        expect = src.get("_virtualQueryString") if d.get("data_type") == "virtual" else (
            src.get("_selectedAnalytic") if d.get("data_type") == "analytic" else src.get("_queryString", ""))
        if d.get("source_text") != (expect or ""):
            errors.append(f"report: source text of {d['name']} is not verbatim")


# ---------------------------------------------------------------- main
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("input", help="KX dashboard JSON file")
    ap.add_argument("-o", "--outdir", help="output directory (default: next to the input)")
    ap.add_argument("--check", action="store_true",
                    help="validate outputs against the apply_notebook_state schema and the example notebooks")
    ap.add_argument("--examples", default=EXAMPLES_DIR, help="directory with example notebook exports")
    ap.add_argument("--console", choices=["10.3", "10.2"], default="10.3",
                    help="Web Console to target: 10.3 (also 10.4 and later; panels, formats, click to filter) "
                         "or 10.2 (those KX components fall back to tables). Default 10.3")
    a = ap.parse_args(argv)
    try:
        with open(a.input, encoding="utf-8") as fh:
            dash = json.load(fh)
    except (OSError, ValueError) as e:
        die(f"cannot read {a.input}: {e}")
    if not isinstance(dash, dict) or "screens" not in dash:
        die("input is not a KX dashboard (no 'screens')")
    outdir = a.outdir or os.path.dirname(os.path.abspath(a.input))
    os.makedirs(outdir, exist_ok=True)
    stem = os.path.basename(a.input)
    for suf in (".json", ".kx"):
        if stem.endswith(suf):
            stem = stem[: -len(suf)]
    conv = Converter(dash, os.path.basename(a.input), console=a.console)
    notebooks = conv.convert()
    exp = conv.export(notebooks)
    rep = conv.report(notebooks)

    def dump(name, obj):
        p = os.path.join(outdir, name)
        with open(p, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
        return p
    written = []
    for nb in notebooks:
        written.append(dump(f"{stem}.{nb['index']}-{slug(nb['screen'] or 'screen')}.apply.json", nb["apply"]))
    written.append(dump(f"{stem}.export.json", exp))
    written.append(dump(f"{stem}.report.json", rep))
    p = os.path.join(outdir, f"{stem}.report.md")
    with open(p, "w", encoding="utf-8") as fh:
        fh.write(report_markdown(rep))
    written.append(p)
    for w in written:
        print(w)
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from kdbmig import journal
        journal.record("dashboards", "convert KX dashboard to Web Console notebooks",
                       subject=f"dashboard:{stem}",
                       input=journal.file_ref(a.input), output=written,
                       note=(f"{len(rep['gaps'])} component(s) with no notebook equivalent; see "
                             f"{stem}.report.md" if rep["gaps"] else None),
                       status="converted (q data sources await translation)",
                       evidence={"summary": rep["summary"], "gaps": rep["gaps"] or None})
    except ImportError:
        pass  # run outside the plugin tree
    if a.check:
        errors = []
        for nb in notebooks:
            check_apply(nb["apply"], f"apply {nb['index']}", errors, modern=conv.modern)
        if os.path.isdir(a.examples):
            check_export(exp, a.examples, errors, modern=conv.modern)
        else:
            errors.append(f"examples directory {a.examples} not found (use --examples)")
        check_invariants(conv, notebooks, rep, errors)
        hard = [e for e in errors if not e.startswith("WARNING")]
        for e in errors:
            print(("warn: " if e.startswith("WARNING") else "FAIL: ") + e, file=sys.stderr)
        if hard:
            sys.exit(1)
        print(f"check OK ({a.console} console): {len(notebooks)} apply payload(s), export compared with "
              f"{len([f for f in os.listdir(a.examples) if f.endswith('.json')])} example notebook(s)")


if __name__ == "__main__":
    main()
