#!/usr/bin/env python3
"""Write tests/dashboards/panels.kx.json: a KX Dashboards file with one widget
of each component the 10.3 Web Console maps to a panel, a custom chart, a
column format or click to filter (gauge, bullet, treemap, radar, sankey,
sunburst, graph, offline map, KPI text, a tree view, horizontal bars,
bubbles, a grid with formats and a row selection, a donut with a selection),
plus the Trade widget, which stays a gap.

Field names follow the KX Dashboards skills in KxSystems/kx-skills (Apache
2.0, copyright KX), read for their documented JSON fields; no KX code is
used. The q in the data sources is ours, written for the synthetic tables of
tests/dashboards/seed.py.

  python3 tests/dashboards/make_panels_fixture.py
"""
import json
import uuid
from pathlib import Path

NS = uuid.UUID("7d1f0c55-0b7e-4d0b-9a77-8f2e5c3a1b10")


def uid(*parts):
    return str(uuid.uuid5(NS, "/".join(parts)))


def data(name):
    return {"_dashboardsType": "data", "value": name}


def vs(path):
    return {"_dashboardsType": "viewstate", "value": path}


def source(name, q, columns, params=(), polling=None):
    return {
        "_dataType": "query", "_dataSource": "kdb", "_connection": "risk_gw",
        "_columns": list(columns), "_queryString": q,
        "_queryParams": [{"name": p, "index": i, "type": t, "value": f"<%{v}%>", "isViewState": True}
                         for i, (p, t, v) in enumerate(params)],
        "_subscriptionType": "polling" if polling else "static",
        "_subscriptionInterval": polling or 3,
        "_hasUpdateQuery": False,
    }


def widget(name, row, col, rs, cs, key, defid, options):
    comp = {"id": uid("comp", name), "key": key, "definitionId": defid, "containerId": None,
            "components": [], "widgets": [], "options": options}
    return {"id": uid("widget", name), "layout": {"row": row, "column": col, "rowSpan": rs, "colSpan": cs},
            "component": comp}


SOURCES = {
    "spreadNow": source("spreadNow", "{[s] select spreadBps: 1e4*(last ask-last bid)%0.5*last ask+last bid from quote where sym=s}",
                        ["spreadBps"], [("s", "symbol", "Filters/sym")], polling=5),
    "deskLimits": source("deskLimits", "select desk, used, lim from limits", ["desk", "used", "lim"]),
    "volBySym": source("volBySym", "select volume: sum size, pctChange: (last price)%(first price)-1 by sector: `equity, sym from trade",
                       ["sector", "sym", "volume", "pctChange"]),
    "bookShape": source("bookShape", "{[s] select bsize: last bsize, asize: last asize by ex from quote where sym=s}",
                        ["ex", "bsize", "asize"], [("s", "symbol", "Filters/sym")]),
    "deskFlows": source("deskFlows", "select notional: sum notional by desk, venue from flows",
                        ["desk", "venue", "notional"]),
    "nodes": source("nodes", "select id: distinct src, label: string src from edges", ["id", "label"]),
    "links": source("links", "select from: src, to: dst from edges", ["from", "to"]),
    "siteLoad": source("siteLoad", "select name, lat, lon, load from sites", ["name", "lat", "lon", "load"]),
    "tradeCount": source("tradeCount", "{[s] select trades: count i from trade where sym=s}", ["trades"],
                         [("s", "symbol", "Filters/sym")], polling=5),
    "volByEx": source("volByEx", "{[s] select volume: sum size, avgSize: avg size by ex from trade where sym=s}",
                      ["ex", "volume", "avgSize"], [("s", "symbol", "Filters/sym")]),
    "lastTrades": source("lastTrades", "{[s] -20#select time, sym, ex, price, size from trade where sym=s}",
                         ["time", "sym", "ex", "price", "size"], [("s", "symbol", "Filters/sym")], polling=2),
    "symTree": source("symTree", "select id, parent, text from booktree", ["id", "parent", "text"]),
    "symList": source("symList", "select distinct sym from trade", ["sym"]),
}

W = []
W.append(widget("gauge", 0, 0, 6, 9, "Gauge", "11178", {
    "version": "v2.2.8.1",
    "Basics": {"Name": "Quoted spread (bps)", "Data": data("spreadNow"),
               "ChartType": {"_Type": "Gauge", "DataColumn": "spreadBps", "Min": 0, "Max": 100, "Color": "#0061FF",
                             "ShowProgress": True},
               "HighlightRules": [{"RuleColor": "#00c853", "RuleOperation": "<", "RuleValue": "10"},
                                  {"RuleColor": "#ffd600", "RuleOperation": "<", "RuleValue": "25"},
                                  {"RuleColor": "#d50000", "RuleOperation": "<=", "RuleValue": "100"}]},
    "Format": {"Format": "Number", "Precision": 1, "Prefix": "", "Suffix": " bps"}}))
W.append(widget("bullet", 0, 9, 6, 9, "Gauge", "11178", {
    "version": "v2.2.8.1",
    "Basics": {"Name": "Limit usage by desk", "Data": data("deskLimits"),
               "ChartType": {"_Type": "Bullet", "ProgressData": "used", "Target": "lim", "AxisData": "desk",
                             "ProgressColor": "#0061FF", "TargetColor": "#F23A66", "Transposed": True,
                             "Min": 0, "Max": 120}, "HighlightRules": []},
    "Format": {"Format": "Formatted Number", "Precision": 0}}))
W.append(widget("treemap", 0, 18, 6, 9, "Heatmap", "5", {
    "version": "v2.3.0.1",
    "Basics": {"Name": "Volume by symbol", "Data": data("volBySym"), "Selected": vs("Filters/sym"),
               "SelectedAttr": "sym", "Focus": "", "Actions": []},
    "Data": [{"Name": "Volume", "Column": "sym", "Size": "volume", "Color": "pctChange", "HighlightRules": []}],
    "ColorPalette": {"ColorType": "Gradient", "SelectedColorScheme": "red green"},
    "GroupBy": {"UseGroupBy": True, "GroupByColumns": "sector", "ShowHeader": True}}))
W.append(widget("radar", 0, 27, 6, 9, "Radar", "1008", {
    "version": "v2.12.0.1",
    "Basics": {"Name": "Displayed size by exchange", "ChartType": "radar", "Data": data("bookShape"),
               "Focus": "", "Selected": "", "SelectedAttr": ""},
    "DataSet": {"Radar": "ex", "Layers": [{"Data": "bsize", "Display": "Bid size"},
                                          {"Data": "asize", "Display": "Ask size"}]}}))
W.append(widget("sankey", 6, 0, 6, 12, "Sankey", "134", {
    "Basics": {"Name": "Notional by desk and venue", "Data": data("deskFlows"), "Focus": ""},
    "AggregateColumn": "notional"}))
W.append(widget("sunburst", 6, 12, 6, 12, "Sunburst", "1134", {
    "Basics": {"Name": "Notional breakdown", "Data": data("deskFlows"), "Focus": "", "NodeClick": "",
               "Selected": vs("Filters/venue"), "Theme": "Dark"}}))
W.append(widget("graph", 6, 24, 6, 12, "Graph", "11110", {
    "version": "v2.2.8",
    "Basic": {"Name": "Process links", "Theme": "Dark", "Selected": vs("Filters/node")},
    "Data": {"Nodes": data("nodes"), "Edges": data("links")}}))
W.append(widget("map", 12, 0, 6, 12, "OfflineMap", "1035", {
    "version": "v2.16.0",
    "Basics": {"Name": "Site load"},
    "Points": [{"Name": "Sites", "DataSource": data("siteLoad"), "ID": "name", "Latitude": "lat",
                "Longitude": "lon", "IconScale": "load", "UseLabel": True, "Label": "name",
                "Actions": [{"_Type": "map", "Trigger": "Click", "Current": "name", "Target": vs("Filters/site")}]}],
    "Lines": []}))
W.append(widget("kpi", 12, 12, 3, 6, "BasicComponents", "17", {
    "Basics": {"ComponentName": "Text", "Name": "Trades today", "Data": data("tradeCount"),
               "Template": "<p><strong>{{this.0.trades}}</strong> trades</p>"}}))
W.append(widget("bars", 12, 18, 6, 9, "ChartGL", "669", {
    "Layers": [{"_Id": "l1", "_Type": "Bar", "Name": "Volume", "Data": data("volByEx"), "XAxis": "ex",
                "YAxis": "volume", "YAxisId": "Y-Axis 1", "Bars": {"BarOrientation": "Horizontal"},
                "Actions": [{"_Type": "map", "Trigger": "Click", "Current": "ex", "Target": vs("Filters/ex")}]}],
    "Yaxes": [{"Position": "Left", "Range": {"UseMinMax": True, "Min": 0, "Max": 150000},
               "Title": {"LabelString": "Shares"}}],
    "Xaxes": [{}],
    "Basics": {"Name": "Volume by exchange"}}))
W.append(widget("bubbles", 12, 27, 6, 9, "ChartGL", "669", {
    "Layers": [{"_Id": "l1", "_Type": "Bubble", "Name": "Avg size", "Data": data("volByEx"), "XAxis": "volume",
                "YAxis": "avgSize", "YAxisId": "Y-Axis 1", "Bubbles": {"RadiusData": "volume"}}],
    "Yaxes": [{"Position": "Left"}], "Xaxes": [{}],
    "Basics": {"Name": "Volume against average size"}}))
W.append(widget("grid", 18, 0, 6, 18, "Datagrid", "21", {
    "Basics": {"Name": "Last trades", "Data": data("lastTrades")},
    "ColumnsConfiguration": [
        {"Field": "time", "DisplayName": "time", "Format": "General"},
        {"Field": "sym", "DisplayName": "sym"},
        {"Field": "price", "DisplayName": "Price", "Format": "Number", "Precision": 3, "Prefix": "$"},
        {"Field": "size", "DisplayName": "size", "Format": "Smart Number", "Precision": 1}],
    "Selection": {"Mode": "Single Row", "SelectedValue": vs("Filters/ex"), "SelectedField": "ex", "Actions": []}}))
W.append(widget("donut", 18, 18, 6, 9, "PieJS", "1009", {
    "Basics": {"Name": "Volume share by exchange", "Data": data("volByEx"), "Selected": vs("Filters/ex")},
    "DataSet": {"Label": "ex", "DonutRatio": 50, "Layers": [{"Segment": "volume", "Display": "Volume"}]}}))
W.append(widget("tree", 18, 27, 6, 9, "TreeView", "2002", {
    "Basics": {"Name": "Desks, books and instruments", "Data": data("symTree"), "NodeId": "id", "NodeParent": "parent",
               "NodeText": "text", "Selected": vs("Filters/node")}}))
W.append(widget("trade", 24, 27, 3, 9, "Trade", "1013", {
    "Basics": {"Name": "Level 2", "Connection": "risk_gw", "Symbols": data("symList"), "Cells": 6}}))

DASH = {
    "id": uid("dashboard"), "name": "Panels fixture", "version": "2.43.0", "rowHeight": 25,
    "screens": [{"id": uid("screen"), "name": "Panels", "rowHeight": 25, "widgets": W}],
    "screenDetails": [{"label": "Panels", "value": uid("screen")}],
    "popups": [], "notifications": {"Notifications": {"Enabled": False, "triggers": []}},
    "viewState": {"Filters": {
        "sym": {"_viewType": True, "_type": "symbol", "_default": "ZION"},
        "ex": {"_viewType": True, "_type": "symbol", "_default": "N"},
        "venue": {"_viewType": True, "_type": "symbol", "_default": "LSE"},
        "node": {"_viewType": True, "_type": "symbol", "_default": "tp"},
        "site": {"_viewType": True, "_type": "symbol", "_default": "London"}}},
    "data": SOURCES,
}

if __name__ == "__main__":
    out = Path(__file__).resolve().parent / "panels.kx.json"
    out.write_text(json.dumps(DASH, indent=1) + "\n")
    print(out)
