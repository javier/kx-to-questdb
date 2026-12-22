#!/usr/bin/env python3
"""Write taq_desk.kx.json: an equities desk monitor as a KX Dashboards file,
written against the TAQ HDB of examples/taq (trade, quote, master and
exnames, date partitioned, as KX's TAQ tooling builds it). Its SQL
translations run on those tables exactly as the plugin loads them. One
screen, laid out as a trader would read it:

- a header strip for the selected symbol and date: last price, change on the
  previous close, VWAP, volume, notional and the national best spread from
  each venue's latest quote;
- 5 minute candles with the running VWAP and volume;
- the day's movers across the names (a treemap: tile size is notional,
  colour the change on the previous close); a click on a tile switches every
  widget to that symbol;
- the size each venue shows at its latest quote, bids left and offers right;
- volume by venue (names from exnames), and each name's volume against its
  average daily volume over the earlier dates in the HDB;
- time and sales coloured by tick direction, and the quoted spread through
  the day.

Field names follow the KX Dashboards skills in KxSystems/kx-skills (Apache
2.0, copyright KX), read for their documented JSON fields; no KX code is
used. The q is ours.

  python3 -I examples/taq/desk/make_dashboard.py
"""
import json
import uuid
from pathlib import Path

NS = uuid.UUID("0b7d4c2e-8a51-4f3b-9c6e-2d1f7a8e5b93")
DATE, SYM = "Filters/date", "Filters/sym"


def uid(*parts):
    return str(uuid.uuid5(NS, "/".join(parts)))


def data(name):
    return {"_dashboardsType": "data", "value": name}


def vs(path):
    return {"_dashboardsType": "viewstate", "value": path}


def param(name, index, typ, path):
    return {"name": name, "index": index, "type": typ, "value": f"<%{path}%>", "IsKdbParam": True,
            "isViewState": True}


def source(q, columns, by_sym=True, polling=5):
    params = [param("d", 0, "date", DATE)] + ([param("s", 1, "symbol", SYM)] if by_sym else [])
    return {"_dataType": "query", "_dataSource": "kdb", "_connection": "taq_hdb",
            "_columns": columns, "_queryString": q, "_queryParams": params,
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


DAY = "date=d, sym=s"
PREV = "pd: last .Q.pv where .Q.pv < d; "   # the previous date in the HDB
NBBO = "v: select by ex from quote where date=d, sym=s; "   # each venue's latest quote
SOURCES = {
    "kpiLast": source(f"{{[d;s] select USD: last price from trade where {DAY}}}", ["USD"], polling=1),
    "kpiChange": source(f"{{[d;s] {PREV}pc: exec last price from trade where date=pd, sym=s; "
                        f"select pct: 0.01 xbar 100 * -1 + (last price) % pc from trade where {DAY}}}",
                        ["pct"], polling=1),
    "kpiVwap": source(f"{{[d;s] select USD: 0.01 xbar size wavg price from trade where {DAY}}}", ["USD"]),
    "kpiVolume": source(f"{{[d;s] select shares: sum size from trade where {DAY}}}", ["shares"]),
    "kpiNotional": source(f"{{[d;s] select USDm: 0.1 xbar 1e-6 * sum price * size from trade where {DAY}}}",
                          ["USDm"]),
    "kpiSpread": source(f"{{[d;s] {NBBO}bb: max v`bid; ba: min v`ask; "
                        "([] bps: enlist 0.1 xbar 1e4 * (ba - bb) % 0.5 * ba + bb)}", ["bps"], polling=1),
    "bars": source(f"{{[d;s] select open: first price, high: max price, low: min price, close: last price "
                   f"by minute: 5 xbar time.minute from trade where {DAY}}}",
                   ["minute", "open", "high", "low", "close"]),
    "vwapLine": source(f"{{[d;s] update vwap: (sums pv) % sums v from select pv: sum price * size, v: sum size "
                       f"by minute: 5 xbar time.minute from trade where {DAY}}}", ["minute", "vwap"]),
    "barVolume": source(f"{{[d;s] select volume: sum size by minute: 5 xbar time.minute from trade where {DAY}}}",
                        ["minute", "volume"]),
    "movers": source(f"{{[d] {PREV}t: select notional: sum price * size, close: last price by sym "
                     "from trade where date=d; p: select pc: last price by sym from trade where date=pd; "
                     "select sym, notional, pctChange: -1 + close % pc from (0!t) lj p}",
                     ["sym", "notional", "pctChange"], by_sym=False, polling=10),
    "venueQuotes": source(f"{{[d;s] {NBBO}select venue: name, bidSize: neg bsize, askSize: asize "
                          "from (0!v) lj `ex xkey exnames}", ["venue", "bidSize", "askSize"], polling=2),
    "venues": source(f"{{[d;s] select volume: sum size by venue: name from (select size, ex from trade "
                     f"where {DAY}) lj `ex xkey exnames}}", ["venue", "volume"]),
    "advUsage": source(f"{{[d] a: select adv: avg v by sym from select v: sum size by date, sym from trade "
                       "where date in .Q.pv where .Q.pv < d; "
                       "0!(select volume: sum size by sym from trade where date=d) lj a}",
                       ["sym", "volume", "adv"], by_sym=False, polling=10),
    "spreadDay": source(f"{{[d;s] select spreadBps: 1e4 * avg (ask - bid) % 0.5 * ask + bid "
                        f"by minute: 5 xbar time.minute from quote where {DAY}}}", ["minute", "spreadBps"]),
    "tape": source(f"{{[d;s] -16#update tick: signum deltas price from select time, ex, price, size, cond "
                   f"from trade where {DAY}}}", ["time", "ex", "price", "size", "cond", "tick"], polling=1),
}

W = [
    kpi("last", "Last", 0, "kpiLast", "USD"),
    kpi("change", "Change", 6, "kpiChange", "pct"),
    kpi("vwap", "VWAP", 12, "kpiVwap", "USD"),
    kpi("volume", "Volume", 18, "kpiVolume", "shares"),
    kpi("notional", "Notional", 24, "kpiNotional", "USDm"),
    kpi("spread", "NBBO spread", 30, "kpiSpread", "bps"),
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
                   "Range": {"UseMinMax": True, "Min": 0, "Max": 400000}}],
        "Xaxes": [{}]}),
    widget("movers", 4, 24, 14, 12, "Heatmap", "5", {
        "Basics": {"Name": "Movers: notional and change on the previous close", "Data": data("movers"),
                   "Selected": vs(SYM), "SelectedAttr": "sym", "Actions": []},
        "Data": [{"Name": "Notional", "Column": "sym", "Size": "notional", "Color": "pctChange"}],
        "ColorPalette": {"ColorType": "Gradient Percentage", "SelectedColorScheme": "red green"},
        "GroupBy": {"UseGroupBy": False}}),
    widget("venueQuotes", 18, 0, 16, 12, "ChartGL", "669", {
        "Basics": {"Name": "Size shown at each venue's latest quote"},
        "Layers": [
            {"_Id": "b", "_Type": "Bar", "Name": "Bid size", "Data": data("venueQuotes"), "XAxis": "venue",
             "YAxis": "bidSize", "YAxisId": "Y-Axis 1", "Bars": {"BarOrientation": "Horizontal"}},
            {"_Id": "a", "_Type": "Bar", "Name": "Offer size", "Data": data("venueQuotes"), "XAxis": "venue",
             "YAxis": "askSize", "YAxisId": "Y-Axis 1", "Bars": {"BarOrientation": "Horizontal"}}],
        "Yaxes": [{"Position": "Left", "Stacked": True, "Title": {"LabelString": "Shares"}}], "Xaxes": [{}]}),
    widget("venues", 18, 12, 16, 9, "PieJS", "1009", {
        "Basics": {"Name": "Volume by venue", "Data": data("venues")},
        "DataSet": {"Label": "venue", "DonutRatio": 55, "Layers": [{"Segment": "volume", "Display": "Volume"}]}}),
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
            {"Field": "ex", "DisplayName": "ex"},
            {"Field": "price", "DisplayName": "price", "Format": "Number", "Precision": 2},
            {"Field": "size", "DisplayName": "size", "Format": "Formatted Number", "Precision": 0},
            {"Field": "cond", "DisplayName": "cond"},
            {"Field": "tick", "DisplayName": "tick"}],
        "HighlightRules": [
            {"Name": "uptick", "ConditionSource": "tick", "ConditionOperator": "==", "ConditionValue": "1",
             "Target": "*", "BackgroundColor": "#00c853"},
            {"Name": "downtick", "ConditionSource": "tick", "ConditionOperator": "==", "ConditionValue": "-1",
             "Target": "*", "BackgroundColor": "#d50000"}],
        "Selection": {"Mode": "Single Row"}}),
    widget("spreadDay", 34, 14, 12, 22, "ChartGL", "669", {
        "Basics": {"Name": "Average quoted spread across venues (bps)"},
        "Layers": [{"_Id": "s", "_Type": "Line", "Name": "Spread", "Data": data("spreadDay"), "XAxis": "minute",
                    "YAxis": "spreadBps", "YAxisId": "Y-Axis 1", "Line": {"Fill": "Solid"}}],
        "Yaxes": [{"Position": "Left"}], "Xaxes": [{}]}),
]

DASH = {
    "id": uid("dashboard"), "name": "TAQ desk monitor", "version": "2.43.0", "rowHeight": 25,
    "screens": [{"id": uid("screen"), "name": "Desk", "rowHeight": 25, "widgets": W}],
    "screenDetails": [{"label": "Desk", "value": uid("screen")}],
    "popups": [], "notifications": {"Notifications": {"Enabled": False, "triggers": []}},
    "viewState": {"Filters": {"date": {"_viewType": True, "_type": "date", "_default": "2026.12.18"},
                              "sym": {"_viewType": True, "_type": "symbol", "_default": "NOVA"}}},
    "data": SOURCES,
}

if __name__ == "__main__":
    out = Path(__file__).resolve().parent / "taq_desk.kx.json"
    out.write_text(json.dumps(DASH, indent=1) + "\n")
    print(out)
