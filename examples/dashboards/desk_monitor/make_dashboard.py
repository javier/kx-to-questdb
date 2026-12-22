#!/usr/bin/env python3
"""Write desk_monitor.kx.json: a single-stock equities desk monitor as a KX
Dashboards file, the README's dashboard example. One screen, laid out as a
trader would read it:

- a header strip: last price, change on the day, VWAP, volume, notional and
  quoted spread for the selected symbol;
- 5 minute candles with the running VWAP and volume;
- the day's movers across the names (a treemap: tile size is notional,
  colour the move); a click on a tile switches every widget to that symbol;
- the order book at the close as a depth chart (cumulative size by price,
  bids and asks);
- volume by venue, and each name's volume against its average daily volume;
- time and sales, buys and sells coloured, and the quoted spread through
  the day.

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


def kpi(name, title, col, src, column):
    """A header tile: a Text component showing one value. The q column is named after the unit
    (USD, pct, shares, bps), which the stat tile shows as its label."""
    return widget(name, 0, col, 4, 6, "BasicComponents", "17", {
        "Basics": {"ComponentName": "Text", "Name": title, "Data": data(src),
                   "Template": f"<h2>{{{{this.0.{column}}}}}</h2>"}})


TODAY = "date=.z.d, sym=s"
SOURCES = {
    "kpiLast": source(f"{{[s] select USD: last price from trade where {TODAY}}}", ["USD"], polling=1),
    "kpiChange": source(f"{{[s] select pct: 0.01 xbar 100 * -1 + (last price) % first price from trade where {TODAY}}}",
                        ["pct"], polling=1),
    "kpiVwap": source(f"{{[s] select USD: 0.01 xbar size wavg price from trade where {TODAY}}}", ["USD"]),
    "kpiVolume": source(f"{{[s] select shares: sum size from trade where {TODAY}}}", ["shares"]),
    "kpiNotional": source(f"{{[s] select USDm: 0.1 xbar 1e-6 * sum price * size from trade where {TODAY}}}",
                          ["USDm"]),
    "kpiSpread": source(f"{{[s] select bps: 0.1 xbar 1e4 * avg (ask - bid) % 0.5 * ask + bid "
                        f"from -300#select from quote where {TODAY}}}", ["bps"], polling=1),
    "bars": source(f"{{[s] select open: first price, high: max price, low: min price, close: last price "
                   f"by minute: 5 xbar time.minute from trade where {TODAY}}}",
                   ["minute", "open", "high", "low", "close"]),
    "vwapLine": source(f"{{[s] update vwap: (sums pv) % sums v from select pv: sum price * size, v: sum size "
                       f"by minute: 5 xbar time.minute from trade where {TODAY}}}", ["minute", "vwap"]),
    "barVolume": source(f"{{[s] select volume: sum size by minute: 5 xbar time.minute from trade where {TODAY}}}",
                        ["minute", "volume"]),
    "movers": source("select notional: sum price * size, pctChange: -1 + (last price) % first price by sym "
                     "from trade where date=.z.d", ["sym", "notional", "pctChange"], by_sym=False, polling=10),
    "depth": source("{[s] b: select price, bidDepth: sums size from `price xdesc select from book "
                    "where sym=s, side=`bid; a: select price, askDepth: sums size from `price xasc select from book "
                    "where sym=s, side=`ask; `price xasc b uj a}", ["price", "bidDepth", "askDepth"], polling=2),
    "venues": source(f"{{[s] select volume: sum size by ex from trade where {TODAY}}}", ["ex", "volume"]),
    "advUsage": source("(select volume: sum size by sym from trade where date=.z.d) lj `sym xkey adv",
                       ["sym", "volume", "adv"], by_sym=False, polling=10),
    "spreadDay": source(f"{{[s] select spreadBps: 1e4 * avg (ask - bid) % 0.5 * ask + bid by minute: 5 xbar time.minute "
                        f"from quote where {TODAY}}}", ["minute", "spreadBps"]),
    "tape": source(f"{{[s] -16#select time, side, ex, price, size from trade where {TODAY}}}",
                   ["time", "side", "ex", "price", "size"], polling=1),
}

W = [
    kpi("last", "Last", 0, "kpiLast", "USD"),
    kpi("change", "Change", 6, "kpiChange", "pct"),
    kpi("vwap", "VWAP", 12, "kpiVwap", "USD"),
    kpi("volume", "Volume", 18, "kpiVolume", "shares"),
    kpi("notional", "Notional", 24, "kpiNotional", "USDm"),
    kpi("spread", "Spread", 30, "kpiSpread", "bps"),
    widget("candles", 4, 0, 14, 24, "ChartGL", "669", {
        "Basics": {"Name": "Price, 5 minute bars, with VWAP and volume"},
        "Layers": [
            {"_Id": "c", "_Type": "Candlestick", "Name": "Price", "Data": data("bars"), "XAxis": "minute",
             "Open": "open", "High": "high", "Low": "low", "Close": "close", "YAxisId": "Y-Axis 1"},
            {"_Id": "w", "_Type": "Line", "Name": "VWAP", "Data": data("vwapLine"), "XAxis": "minute",
             "YAxis": "vwap", "YAxisId": "Y-Axis 1", "Line": {"Fill": "No Fill"}},
            {"_Id": "v", "_Type": "Bar", "Name": "Volume", "Data": data("barVolume"), "XAxis": "minute",
             "YAxis": "volume", "YAxisId": "Y-Axis 2"}],
        "Yaxes": [{"Position": "Left", "Title": {"LabelString": "Price"}},
                  {"Position": "Right", "Title": {"LabelString": "Volume"},
                   "Range": {"UseMinMax": True, "Min": 0, "Max": 1000000}}],
        "Xaxes": [{}]}),
    widget("movers", 4, 24, 14, 12, "Heatmap", "5", {
        "Basics": {"Name": "Movers: notional and change by symbol", "Data": data("movers"), "Selected": vs(SYM),
                   "SelectedAttr": "sym", "Actions": []},
        "Data": [{"Name": "Notional", "Column": "sym", "Size": "notional", "Color": "pctChange"}],
        "ColorPalette": {"ColorType": "Gradient Percentage", "SelectedColorScheme": "red green"},
        "GroupBy": {"UseGroupBy": False}}),
    widget("depth", 18, 0, 16, 12, "ChartGL", "669", {
        "Basics": {"Name": "Order book depth at the close"},
        "Layers": [
            {"_Id": "b", "_Type": "Line", "Name": "Bids", "Data": data("depth"), "XAxis": "price",
             "YAxis": "bidDepth", "YAxisId": "Y-Axis 1",
             "Line": {"Fill": "Solid", "Interpolation": {"Interpolation": "Stepped"}}},
            {"_Id": "a", "_Type": "Line", "Name": "Asks", "Data": data("depth"), "XAxis": "price",
             "YAxis": "askDepth", "YAxisId": "Y-Axis 1",
             "Line": {"Fill": "Solid", "Interpolation": {"Interpolation": "Stepped"}}}],
        "Yaxes": [{"Position": "Left", "Title": {"LabelString": "Cumulative size"}}], "Xaxes": [{}]}),
    widget("venues", 18, 12, 16, 9, "PieJS", "1009", {
        "Basics": {"Name": "Volume by venue", "Data": data("venues")},
        "DataSet": {"Label": "ex", "DonutRatio": 55, "Layers": [{"Segment": "volume", "Display": "Volume"}]}}),
    widget("adv", 18, 21, 16, 15, "Gauge", "11178", {
        "Basics": {"Name": "Volume against average daily volume", "Data": data("advUsage"),
                   "ChartType": {"_Type": "Bullet", "ProgressData": "volume", "Target": "adv", "AxisData": "sym",
                                 "ProgressColor": "#0061FF", "Transposed": True, "Min": 0},
                   "HighlightRules": []},
        "Format": {"Format": "Smart Number", "Precision": 1}}),
    widget("tape", 34, 0, 12, 14, "Datagrid", "21", {
        "Basics": {"Name": "Time and sales", "Data": data("tape")},
        "ColumnsConfiguration": [
            {"Field": "time", "DisplayName": "time"},
            {"Field": "side", "DisplayName": "side"},
            {"Field": "ex", "DisplayName": "ex"},
            {"Field": "price", "DisplayName": "price", "Format": "Number", "Precision": 2},
            {"Field": "size", "DisplayName": "size", "Format": "Formatted Number", "Precision": 0}],
        "HighlightRules": [
            {"Name": "buy", "ConditionSource": "side", "ConditionOperator": "==", "ConditionValue": "B",
             "Target": "*", "BackgroundColor": "#00c853"},
            {"Name": "sell", "ConditionSource": "side", "ConditionOperator": "==", "ConditionValue": "S",
             "Target": "*", "BackgroundColor": "#d50000"}],
        "Selection": {"Mode": "Single Row"}}),
    widget("spreadDay", 34, 14, 12, 22, "ChartGL", "669", {
        "Basics": {"Name": "Quoted spread through the day (bps)"},
        "Layers": [{"_Id": "s", "_Type": "Line", "Name": "Spread", "Data": data("spreadDay"), "XAxis": "minute",
                    "YAxis": "spreadBps", "YAxisId": "Y-Axis 1", "Line": {"Fill": "Solid"}}],
        "Yaxes": [{"Position": "Left"}], "Xaxes": [{}]}),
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
