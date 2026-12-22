#!/usr/bin/env python3
"""Write desk_monitor.kx.json: an equities desk monitor as a KX Dashboards
file, the README's dashboard example. One screen: KPI tiles, 5 minute candles
with volume, a treemap of the day's moves, a spread gauge, venue shares,
volume against average daily volume, the spread through the day and the last
trades. A click on a treemap tile switches every symbol-filtered widget.

Field names follow the KX Dashboards skills in KxSystems/kx-skills (Apache
2.0, copyright KX), read for their documented JSON fields; no KX code is
used. The q is ours, written for the synthetic tables of seed.py.

  python3 -I examples/dashboards/desk_monitor/make_dashboard.py
"""
import json
import uuid
from pathlib import Path

NS = uuid.UUID("3c8e1f6a-52d4-4b1e-9a0f-6d7c2b9e4f11")
SYM = "Filters/sym"


def uid(*parts):
    return str(uuid.uuid5(NS, "/".join(parts)))


def data(name):
    return {"_dashboardsType": "data", "value": name}


def vs(path):
    return {"_dashboardsType": "viewstate", "value": path}


def source(q, columns, by_sym=True, polling=5):
    return {"_dataType": "query", "_dataSource": "kdb", "_connection": "desk_gw",
            "_columns": columns, "_queryString": q,
            "_queryParams": [{"name": "s", "index": 0, "type": "symbol", "value": f"<%{SYM}%>",
                              "isViewState": True}] if by_sym else [],
            "_subscriptionType": "polling", "_subscriptionInterval": polling, "_hasUpdateQuery": False}


def widget(name, row, col, rs, cs, key, defid, options):
    comp = {"id": uid("comp", name), "key": key, "definitionId": defid, "containerId": None,
            "components": [], "widgets": [], "options": options}
    return {"id": uid("widget", name), "layout": {"row": row, "column": col, "rowSpan": rs, "colSpan": cs},
            "component": comp}


def kpi(name, title, row, col, src, column):
    return widget(name, row, col, 4, 9, "BasicComponents", "17", {
        "Basics": {"ComponentName": "Text", "Name": title, "Data": data(src),
                   "Template": f"<h2>{{{{this.0.{column}}}}}</h2>"}})


SOURCES = {
    "kpiTrades": source("{[s] select trades: count i from trade where date=.z.d, sym=s}", ["trades"]),
    "kpiNotional": source("{[s] select notionalMm: 0.1 xbar 1e-6 * sum price * size from trade where date=.z.d, sym=s}",
                          ["notionalMm"]),
    "kpiVwap": source("{[s] select vwap: 0.01 xbar size wavg price from trade where date=.z.d, sym=s}", ["vwap"]),
    "kpiMove": source("{[s] select movePct: 0.01 xbar 100 * -1 + (last price) % first price from trade where date=.z.d, sym=s}",
                      ["movePct"]),
    "bars": source("{[s] select open: first price, high: max price, low: min price, close: last price by 5 xbar time.minute "
                   "from trade where date=.z.d, sym=s}", ["minute", "open", "high", "low", "close"]),
    "barVolume": source("{[s] select volume: sum size by 5 xbar time.minute from trade where date=.z.d, sym=s}",
                        ["minute", "volume"]),
    "movers": source("select notional: sum price * size, pctChange: -1 + (last price) % first price by sym "
                     "from trade where date=.z.d", ["sym", "notional", "pctChange"], by_sym=False, polling=10),
    "spreadNow": source("{[s] select spreadBps: 1e4 * avg (ask - bid) % 0.5 * ask + bid from -300#select from quote "
                        "where date=.z.d, sym=s}", ["spreadBps"], polling=2),
    "venues": source("{[s] select volume: sum size by ex from trade where date=.z.d, sym=s}", ["ex", "volume"]),
    "advUsage": source("(select volume: sum size by sym from trade where date=.z.d) lj `sym xkey adv",
                       ["sym", "volume", "adv"], by_sym=False, polling=10),
    "spreadDay": source("{[s] select spreadBps: 1e4 * avg (ask - bid) % 0.5 * ask + bid by 5 xbar time.minute "
                        "from quote where date=.z.d, sym=s}", ["minute", "spreadBps"]),
    "tape": source("{[s] -14#select time, side, ex, price, size from trade where date=.z.d, sym=s}",
                   ["time", "side", "ex", "price", "size"], polling=1),
}

W = [
    kpi("trades", "Trades today", 0, 0, "kpiTrades", "trades"),
    kpi("notional", "Notional ($m)", 0, 9, "kpiNotional", "notionalMm"),
    kpi("vwap", "VWAP", 0, 18, "kpiVwap", "vwap"),
    kpi("move", "Day move (%)", 0, 27, "kpiMove", "movePct"),
    widget("candles", 4, 0, 13, 24, "ChartGL", "669", {
        "Basics": {"Name": "Price, 5 minute bars"},
        "Layers": [
            {"_Id": "c", "_Type": "Candlestick", "Name": "Price", "Data": data("bars"), "XAxis": "minute",
             "Open": "open", "High": "high", "Low": "low", "Close": "close", "YAxisId": "Y-Axis 1"},
            {"_Id": "v", "_Type": "Bar", "Name": "Volume", "Data": data("barVolume"), "XAxis": "minute",
             "YAxis": "volume", "YAxisId": "Y-Axis 2"}],
        "Yaxes": [{"Position": "Left", "Title": {"LabelString": "Price"}},
                  {"Position": "Right", "Title": {"LabelString": "Volume"},
                   "Range": {"UseMinMax": True, "Min": 0, "Max": 1000000}}],
        "Xaxes": [{}]}),
    widget("movers", 4, 24, 13, 12, "Heatmap", "5", {
        "Basics": {"Name": "Notional and day move by symbol", "Data": data("movers"), "Selected": vs(SYM),
                   "SelectedAttr": "sym", "Actions": []},
        "Data": [{"Name": "Notional", "Column": "sym", "Size": "notional", "Color": "pctChange"}],
        "ColorPalette": {"ColorType": "Gradient Percentage", "SelectedColorScheme": "red green"},
        "GroupBy": {"UseGroupBy": False}}),
    widget("spread", 17, 0, 16, 9, "Gauge", "11178", {
        "Basics": {"Name": "Quoted spread, last 300 quotes", "Data": data("spreadNow"),
                   "ChartType": {"_Type": "Gauge", "DataColumn": "spreadBps", "Min": 0, "Max": 20, "Color": "#0061FF",
                                 "ShowProgress": True},
                   "HighlightRules": [{"RuleColor": "#00c853", "RuleOperation": "<", "RuleValue": "5"},
                                      {"RuleColor": "#ffd600", "RuleOperation": "<", "RuleValue": "10"},
                                      {"RuleColor": "#d50000", "RuleOperation": "<=", "RuleValue": "20"}]},
        "Format": {"Format": "Number", "Precision": 1, "Suffix": " bps"}}),
    widget("venues", 17, 9, 16, 9, "PieJS", "1009", {
        "Basics": {"Name": "Volume by venue", "Data": data("venues")},
        "DataSet": {"Label": "ex", "DonutRatio": 55, "Layers": [{"Segment": "volume", "Display": "Volume"}]}}),
    widget("adv", 17, 18, 16, 18, "Gauge", "11178", {
        "Basics": {"Name": "Volume against average daily volume", "Data": data("advUsage"),
                   "ChartType": {"_Type": "Bullet", "ProgressData": "volume", "Target": "adv", "AxisData": "sym",
                                 "ProgressColor": "#0061FF", "Transposed": True, "Min": 0},
                   "HighlightRules": []},
        "Format": {"Format": "Smart Number", "Precision": 1}}),
    widget("spreadDay", 33, 0, 12, 18, "ChartGL", "669", {
        "Basics": {"Name": "Quoted spread through the day (bps)"},
        "Layers": [{"_Id": "s", "_Type": "Line", "Name": "Spread", "Data": data("spreadDay"), "XAxis": "minute",
                    "YAxis": "spreadBps", "YAxisId": "Y-Axis 1", "Line": {"Fill": "Solid"}}],
        "Yaxes": [{"Position": "Left"}], "Xaxes": [{}]}),
    widget("tape", 33, 18, 12, 18, "Datagrid", "21", {
        "Basics": {"Name": "Last trades", "Data": data("tape")},
        "ColumnsConfiguration": [
            {"Field": "time", "DisplayName": "time"},
            {"Field": "side", "DisplayName": "side"},
            {"Field": "ex", "DisplayName": "ex"},
            {"Field": "price", "DisplayName": "price", "Format": "Number", "Precision": 2, "HighlightChanges": True},
            {"Field": "size", "DisplayName": "size", "Format": "Formatted Number", "Precision": 0}],
        "HighlightRules": [
            {"Name": "buy", "ConditionSource": "side", "ConditionOperator": "==", "ConditionValue": "B",
             "Target": "side", "BackgroundColor": "#00c853"},
            {"Name": "sell", "ConditionSource": "side", "ConditionOperator": "==", "ConditionValue": "S",
             "Target": "side", "BackgroundColor": "#d50000"}],
        "Selection": {"Mode": "Single Row"}}),
]

DASH = {
    "id": uid("dashboard"), "name": "Equities desk monitor", "version": "2.43.0", "rowHeight": 25,
    "screens": [{"id": uid("screen"), "name": "Desk", "rowHeight": 25, "widgets": W}],
    "screenDetails": [{"label": "Desk", "value": uid("screen")}],
    "popups": [], "notifications": {"Notifications": {"Enabled": False, "triggers": []}},
    "viewState": {"Filters": {"sym": {"_viewType": True, "_type": "symbol", "_default": "NOVA"}}},
    "data": SOURCES,
}

if __name__ == "__main__":
    out = Path(__file__).resolve().parent / "desk_monitor.kx.json"
    out.write_text(json.dumps(DASH, indent=1) + "\n")
    print(out)
