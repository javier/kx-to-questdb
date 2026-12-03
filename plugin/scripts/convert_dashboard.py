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

Usage:
  convert.py INPUT.json [-o OUTDIR] [--check] [--examples DIR]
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
CHART_MIN_PX = 296      # apply_notebook_state: charts need >= 296px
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
    def __init__(self, dash, source_name):
        self.d = dash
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
    def new_cell(self, name, value, ctype="sql", mode=None, chart=None, hl=None, refresh=None, kind="table"):
        return OrderedDict(
            id=None, name=(name or None) and name[:100], value=value, preserve_value=None, type=ctype,
            mode=mode, auto_refresh=refresh, editor_height=None, result_height=None,
            view=None if ctype == "markdown" else "result", chart_config=chart, grid=None,
            highlight_config=hl, _kind=kind)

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
                    notes.append(f"layer {name}: horizontal bars drawn vertical")
            elif t == "Waterfall":
                nt = "bar"
                notes.append(f"layer {name}: Waterfall drawn as plain bars; compute running totals in SQL if needed")
            elif t == "Bubble":
                nt = "scatter"
                rd = (L.get("Bubbles") or {}).get("RadiusData")
                if rd and rd != "Fixed Size":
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
            key = (ds, nt, side, part)
            g = groups.get(key)
            if g is None:
                g = groups[key] = OrderedDict(ds=ds, type=nt, axis=side, names=[], y=[], wildcard=False,
                                              ohlc=None, part=part)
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
                self.note_actions(L.get("Actions"), title)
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
            q = OrderedDict(type=g["type"],
                            y_columns=None if (g["type"] == "candlestick" or g["wildcard"]) else list(g["y"]),
                            ohlc=g["ohlc"], partition_by_column=g["part"], axis=g["axis"], enabled=None,
                            name=" / ".join(g["names"]) or None)
            queries.append(q)
            stmts.append(self.placeholder(g["ds"], role=f"{g['type']} series {q['name'] or ''}".strip()))
        right_axis = None
        if any(g["axis"] == "right" for g in glist):
            rax = next((a for a in yaxes if a.get("Position") == "Right"), {})
            t = rax.get("Title") or {}
            rng = rax.get("Range") or {}

            def num(v):
                try:
                    return float(v)
                except (TypeError, ValueError):
                    return None
            rnames = [n for g in glist if g["axis"] == "right" for n in g["names"]]
            right_axis = OrderedDict(name=(t.get("LabelString") or " / ".join(rnames) or "Right axis"),
                                     min=num(rng.get("Min")) if rng.get("UseMinMax") else None,
                                     max=num(rng.get("Max")) if rng.get("UseMinMax") else None)
        if (first_y.get("Range") or {}).get("UseMinMax"):
            notes.append("left axis min/max not carried (apply_notebook_state has right_axis only)")
        if any(a.get("Type") == "Logarithmic" for a in yaxes):
            notes.append("logarithmic axis drawn linear")
        chart = OrderedDict(x_column=x_cols[0] if x_cols else None, queries=queries, right_axis=right_axis)
        refresh = self.refresh_for([g["ds"] for g in glist])
        return self.new_cell(title, ";\n".join(stmts), mode="draw", chart=chart, refresh=refresh, kind="chart")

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
        fmts = [f"{c['Field']}={c.get('Format')}/{c.get('Precision')}" for c in cols
                if c.get("Format") not in (None, "General")]
        if fmts:
            notes.append("number/date formats not carried (round or cast in SQL): " + ", ".join(fmts))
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
        if sel.get("Actions"):
            self.note_actions(sel["Actions"], title)
        if is_ref(sel.get("SelectedValue"), "viewstate"):
            notes.append(f"row selection published to ViewState {sel['SelectedValue']['value']}: no equivalent")
            self.gaps.append(OrderedDict(item="Datagrid selection to ViewState", where=title,
                                         fallback="set the variable by hand"))
        hl = self.highlight_from_datagrid(comp, notes) if kind == "Datagrid" else None
        if kind == "Datatable":
            notes.append("pivot attributes (rows, columns, values) move into the translated SQL (PIVOT)")
        refresh = self.refresh_for([ds])
        return self.new_cell(title, self.placeholder(ds, role="table"), mode="run", hl=hl, refresh=refresh)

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
        if (dset.get("DonutRatio") or 0) > 0:
            notes.append("donut hole not carried (pie)")
        if is_ref(b.get("Selected"), "viewstate") or is_ref(b.get("Focus"), "viewstate"):
            notes.append("segment click to ViewState not carried")
            self.gaps.append(OrderedDict(item="Pie selection to ViewState", where=title, fallback="set the variable by hand"))
        if b.get("Actions"):
            self.note_actions(b["Actions"], title)
        q = OrderedDict(type="pie", y_columns=[seg] if seg else None, ohlc=None, partition_by_column=None,
                        axis=None, enabled=None, name=(layers[0].get("Display") or None) if layers else None)
        chart = OrderedDict(x_column=dset.get("Label"), queries=[q], right_axis=None)
        return self.new_cell(title, self.placeholder(ds, role="pie"), mode="draw", chart=chart,
                             refresh=self.refresh_for([ds]), kind="chart")

    def generic_chart_cell(self, comp, title, notes, ctype):
        refs = walk_refs(comp, "data")
        if not refs:
            return None
        if len(refs) > 1:
            notes.append(f"several data sources {refs}; only the first is charted")
        if ctype == "candlestick":
            q = OrderedDict(type="candlestick", y_columns=None,
                            ohlc=OrderedDict(open="open", high="high", low="low", close="close"),
                            partition_by_column=None, axis=None, enabled=None, name=None)
            notes.append("ohlc column names guessed as open/high/low/close (inferred); fix after translation")
        else:
            q = OrderedDict(type=ctype, y_columns=None, ohlc=None, partition_by_column=None, axis=None,
                            enabled=None, name=None)
            notes.append("layer schema not documented in kx-skills; drawn as a line of all numeric columns (inferred)")
        chart = OrderedDict(x_column=None, queries=[q], right_axis=None)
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

    def gap_cell(self, comp, kind, title, notes):
        refs = walk_refs(comp, "data")
        advice = GAP_ADVICE.get(kind, "No notebook equivalent.")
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
                c["result_height"] = clamp(px, CHART_MIN_PX, MAX_PX)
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
            maximized_cell_id=None, variables=self.variables,
            cells=[OrderedDict((k, v) for k, v in c.items() if not k.startswith("_")) for c in out])
        return OrderedDict(index=si + 1, screen=screen.get("name"), screen_id=screen.get("id"), label=label,
                           apply=apply, _cells=out)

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
                        e["chartConfig"] = self.export_chart(c["chart_config"])
                        ttypes[f"notebookViewState.cells.{pos}.chartConfig.queries"] = "arrayNonindexKeys"
                        for qi, q in enumerate(e["chartConfig"]["queries"]):
                            if "yColumns" in q:
                                ttypes[f"notebookViewState.cells.{pos}.chartConfig.queries.{qi}.yColumns"] = "arrayNonindexKeys"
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
                for k in ("result", "lastRunStatus", "lastRunError"):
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
    def export_chart(cc):
        out = OrderedDict(xColumn=cc["x_column"]) if cc.get("x_column") else OrderedDict()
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
            qs.append(e)
        out["queries"] = qs
        ra = cc.get("right_axis")
        if ra:
            out["rightAxis"] = OrderedDict((k, v) for k, v in ra.items() if v is not None)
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
                    chart_types=[q["type"] for q in (c.get("chart_config") or {}).get("queries") or []] or None,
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


def check_apply(a, where, errors):
    """Assert the payload matches the apply_notebook_state input schema (transcribed from the MCP tool)."""
    def err(msg):
        errors.append(f"{where}: {msg}")
    if set(a) != APPLY_TOP:
        err(f"top-level keys {sorted(set(a) ^ APPLY_TOP)} differ")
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
        if set(c) != APPLY_CELL:
            err(f"{cw}: keys {sorted(set(c) ^ APPLY_CELL)} differ")
            continue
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
            lo = CHART_MIN_PX if c["mode"] == "draw" else TABLE_MIN_PX
            if not (lo <= rh <= MAX_PX):
                err(f"{cw}: result_height {rh} outside {lo}..{MAX_PX}")
        if c["mode"] == "draw":
            cc = c["chart_config"]
            if not cc or set(cc) != {"x_column", "queries", "right_axis"}:
                err(f"{cw}: chart_config keys")
                continue
            stmts = split_statements(c["value"] or "")
            if len(cc["queries"] or []) != len(stmts):
                err(f"{cw}: {len(cc['queries'] or [])} chart queries for {len(stmts)} statements")
            for q in cc["queries"] or []:
                if q is None:
                    continue
                if set(q) != APPLY_QUERY:
                    err(f"{cw}: query keys {sorted(set(q) ^ APPLY_QUERY)}")
                if q["type"] not in CHART_TYPES:
                    err(f"{cw}: chart type {q['type']}")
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


def check_export(exp, examples_dir, errors):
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
        if path not in ref:
            errors.append(f"export: path {path} not present in the example notebooks")
            continue
        bad = node["types"] - ref[path]["types"] - EXPORT_TYPE_EXCEPTIONS.get(path, set())
        if bad:
            errors.append(f"export: {path} has types {sorted(bad)}, examples have {sorted(ref[path]['types'])}")
        if node["keys"]:
            allowed = set().union(*ref[path]["keys"]) if ref[path]["keys"] else set()
            required = set.intersection(*ref[path]["keys"]) if ref[path]["keys"] else set()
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
    conv = Converter(dash, os.path.basename(a.input))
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
            check_apply(nb["apply"], f"apply {nb['index']}", errors)
        if os.path.isdir(a.examples):
            check_export(exp, a.examples, errors)
        else:
            errors.append(f"examples directory {a.examples} not found (use --examples)")
        check_invariants(conv, notebooks, rep, errors)
        hard = [e for e in errors if not e.startswith("WARNING")]
        for e in errors:
            print(("warn: " if e.startswith("WARNING") else "FAIL: ") + e, file=sys.stderr)
        if hard:
            sys.exit(1)
        print(f"check OK: {len(notebooks)} apply payload(s), export compared with "
              f"{len([f for f in os.listdir(a.examples) if f.endswith('.json')])} example notebook(s)")


if __name__ == "__main__":
    main()
