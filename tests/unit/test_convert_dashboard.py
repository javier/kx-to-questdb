"""convert_dashboard: the panels fixture and the TAQ dashboard convert for both
consoles, every payload matches the target's apply_notebook_state schema, and
each KX component lands on the expected panel, chart or fallback."""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "plugin" / "scripts"))
import convert_dashboard as cd  # noqa: E402

PANELS = ROOT / "tests" / "dashboards" / "panels.kx.json"
TAQ = ROOT / "examples" / "taq" / "dashboards" / "taq_market_monitor.kx.json"


def convert(path, console):
    conv = cd.Converter(json.loads(path.read_text()), path.name, console=console)
    notebooks = conv.convert()
    return conv, notebooks


def cells_by_name(notebooks):
    return {c["name"]: c for nb in notebooks for c in nb["apply"]["cells"]}


class TestSchema(unittest.TestCase):
    def test_payloads_match_the_target_schema(self):
        for path in (PANELS, TAQ):
            for console in ("10.3", "10.2"):
                conv, notebooks = convert(path, console)
                errors = []
                for nb in notebooks:
                    cd.check_apply(nb["apply"], f"{path.name} {console}", errors, modern=conv.modern)
                rep = conv.report(notebooks)
                cd.check_invariants(conv, notebooks, rep, errors)
                self.assertEqual([e for e in errors if not e.startswith("WARNING")], [], (path.name, console))

    def test_export_has_the_console_fields(self):
        conv, notebooks = convert(PANELS, "10.3")
        exp = conv.export(notebooks)
        cells = {c["name"]: c for c in exp["data"]["data"][0]["rows"][0]["notebookViewState"]["cells"]}
        self.assertEqual(cells["Volume by symbol"]["chartConfig"]["visual"]["columns"]["path"], ["sector", "sym"])
        self.assertEqual(cells["Last trades"]["formats"]["price"]["decimals"], 3)
        self.assertEqual(cells["Volume share by exchange"]["interactions"], {"click": {"variable": "Filters_ex", "column": "ex"}})
        self.assertIn("radar", cells["Displayed size by exchange"]["chartConfig"]["custom"]["option"])
        self.assertIsNone(cells["Quoted spread (bps)"]["chartConfig"]["xColumn"])
        # highlight rules in the console's stored shape, hue names as palette tokens
        dconv, dnb = convert(ROOT / "examples" / "dashboards" / "desk_monitor" / "desk_monitor.kx.json", "10.3")
        dcells = {c["name"]: c for c in dconv.export(dnb)["data"]["data"][0]["rows"][0]["notebookViewState"]["cells"]}
        buy = dcells["Time and sales"]["highlightConfig"]["rules"][0]
        self.assertEqual((buy["kind"], buy["target"], buy["appliesTo"], buy["color"], buy["condition"]),
                         ("value", {"kind": "column", "name": "side"}, "row", "dataPositive",
                          {"op": "eq", "value": "B"}))
        # table cells carry the run marker the console needs to run them on first open
        self.assertEqual(cells["Last trades"]["lastRunStatus"], "success")
        self.assertEqual(cells["Quoted spread (bps)"]["lastRunStatus"], 0)


class TestPanels(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.conv, notebooks = convert(PANELS, "10.3")
        cls.cells = cells_by_name(notebooks)

    def visual(self, name):
        return self.cells[name]["chart_config"]["visual"]

    def test_gauge_rules_become_thresholds(self):
        v = self.visual("Quoted spread (bps)")
        self.assertEqual((v["type"], v["columns"]["value"], v["min"], v["max"]), ("gauge", "spreadBps", 0, 100))
        f = self.cells["Quoted spread (bps)"]["formats"][0]
        # KX: below 10 green, below 25 amber, up to 100 red; console: at or above a threshold
        self.assertEqual(f["base_tone"], "green")
        self.assertEqual([(t["value"], t["tone"]) for t in f["thresholds"]],
                         [(10, "amber"), (25, "red"), (100, "blue")])
        self.assertEqual((f["decimals"], f["suffix"]), (1, " bps"))

    def test_bullet(self):
        v = self.visual("Limit usage by desk")
        self.assertEqual(v["type"], "bullet")
        self.assertEqual({k: v["columns"][k] for k in ("label", "value", "target")},
                         {"label": "desk", "value": "used", "target": "lim"})

    def test_treemap_with_click(self):
        v = self.visual("Volume by symbol")
        self.assertEqual((v["type"], v["columns"]["path"], v["columns"]["value"], v["columns"]["change"]),
                         ("treemap", ["sector", "sym"], "volume", "pctChange"))
        self.assertEqual(self.cells["Volume by symbol"]["interactions"]["click"],
                         {"variable": "Filters_sym", "column": "sym"})

    def test_radar_custom_chart(self):
        cc = self.cells["Displayed size by exchange"]["chart_config"]
        opt = json.loads(cc["custom_option_json"])
        self.assertEqual(cc["queries"], [])
        self.assertEqual(opt["radar"]["indicator"]["$rows"]["name"], "ex")
        self.assertEqual([d["value"]["$rows"]["column"] for d in opt["series"][0]["data"]], ["bsize", "asize"])

    def test_flows_hierarchy_graph_map_stat(self):
        self.assertEqual(self.visual("Notional by desk and venue")["columns"]["from"], "desk")
        self.assertEqual(self.visual("Notional breakdown")["columns"]["path"], ["desk", "venue"])
        g = self.visual("Process links")["columns"]
        self.assertEqual((g["from"], g["to"], g["value"]), ("from", "to", "weight"))
        m = self.visual("Site load")
        self.assertEqual((m["type"], m["map_mode"], m["columns"]["lat"], m["columns"]["lon"]),
                         ("map", "points", "lat", "lon"))
        self.assertEqual(self.cells["Site load"]["interactions"]["click"]["variable"], "Filters_site")
        self.assertEqual(self.visual("Trades today")["type"], "stat")

    def test_chart_options(self):
        bars = self.cells["Volume by exchange"]["chart_config"]
        self.assertTrue(bars["horizontal"])
        self.assertEqual(bars["left_axis"], {"name": "Shares", "min": 0.0, "max": 150000.0})
        bubbles = self.cells["Volume against average size"]["chart_config"]["queries"][0]
        self.assertEqual(bubbles["scatter"], {"size": "volume", "color": None})
        pie = self.cells["Volume share by exchange"]["chart_config"]["queries"][0]
        self.assertEqual(pie["pie_shape"], "donut")

    def test_grid_formats_and_selection(self):
        c = self.cells["Last trades"]
        self.assertEqual([(f["column"], f["kind"], f["decimals"], f["compact"]) for f in c["formats"]],
                         [("price", "number", 3, None), ("size", "number", 1, True)])
        self.assertEqual(c["formats"][0]["prefix"], "$")
        self.assertEqual(c["interactions"]["click"], {"variable": "Filters_ex", "column": "ex"})

    def test_tree_view(self):
        c = self.cells["Desks, books and instruments"]
        opt = json.loads(c["chart_config"]["custom_option_json"])
        rows = opt["series"][0]["data"]["$rows"]
        self.assertEqual(opt["series"][0]["type"], "tree")
        self.assertEqual((rows["shape"], rows["path"], rows["value"]),
                         ("tree", ["root", "level1", "level2", "level3"], "size"))
        self.assertIn("TreeView selection to ViewState", [g["item"] for g in self.conv.gaps])

    def test_gaps_stay_gaps(self):
        self.assertEqual(self.cells["[Trade] Level 2"]["type"], "markdown")
        self.assertIn("orderBook", self.cells["[Trade] Level 2"]["value"])


class TestOldConsole(unittest.TestCase):
    def test_fallbacks_and_no_new_keys(self):
        conv, notebooks = convert(PANELS, "10.2")
        cells = cells_by_name(notebooks)
        self.assertEqual(cells["[Gauge] Quoted spread (bps)"]["mode"], "run")
        self.assertEqual(cells["[Heatmap] Volume by symbol"]["mode"], "run")
        self.assertEqual(cells["[TreeView] Desks, books and instruments"]["mode"], "run")
        for c in cells.values():
            self.assertNotIn("formats", c)
            self.assertNotIn("interactions", c)
            if c.get("chart_config"):
                self.assertEqual(set(c["chart_config"]), {"x_column", "queries", "right_axis"})
        self.assertNotIn("notebook_mode", notebooks[0]["apply"])


if __name__ == "__main__":
    unittest.main()
