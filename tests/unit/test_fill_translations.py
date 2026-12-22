"""fill_translations: placeholders filled, highlight rules pointed at the
columns the translated query returns."""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "plugin" / "scripts"))
from fill_translations import fill, fix_columns, fix_highlight, fix_tree_path, set_defaults  # noqa: E402

SQL = 'SELECT time AS "Time", sym AS "Symbol", ex AS "Exch", price AS "Price", size FROM trade'


def hc(*cols, identity=()):
    return {"identity_columns": list(identity), "rules": [{"column": c} for c in cols]}


class TestFill(unittest.TestCase):
    def test_fill(self):
        text = "-- TODO(translate) data source \"a\"\nSELECT 'TODO(translate): a' AS todo"
        out, done, left = fill(text, {"a": "SELECT 1"})
        self.assertEqual(done, ["a"])
        self.assertEqual(left, [])
        self.assertIn("SELECT 1", out)
        self.assertIn('translated data source "a"', out)

    def test_left_todo(self):
        out, done, left = fill("SELECT 'TODO(translate): b' AS todo", {})
        self.assertEqual((done, left), ([], ["b"]))


class TestHighlight(unittest.TestCase):
    COLS = ["Time", "Symbol", "Exch", "Price", "size"]

    def test_alias_case_and_identity(self):
        h = hc("price", "ex", "size", identity=["sym"])
        changes, missing = fix_highlight(h, self.COLS, SQL)
        self.assertEqual(missing, [])
        self.assertEqual([r["column"] for r in h["rules"]], ["Price", "Exch", "size"])
        self.assertEqual(h["identity_columns"], ["Symbol"])
        self.assertIn("ex -> Exch", changes)

    def test_missing(self):
        h = hc("bsize")
        changes, missing = fix_highlight(h, self.COLS, SQL)
        self.assertEqual(missing, ["bsize"])

    def test_spaces_in_alias(self):
        h = hc("bsize")
        _, missing = fix_highlight(h, ["Bid size"], 'SELECT bsize AS "Bid size" FROM quote')
        self.assertEqual(missing, [])
        self.assertEqual(h["rules"][0]["column"], "Bid size")


class TestPanelColumns(unittest.TestCase):
    """10.3 cells: formats, the click binding and panel roles follow the query's columns too."""

    def test_formats_click_and_visual(self):
        cell = {"highlight_config": None,
                "formats": [{"column": "price"}],
                "interactions": {"click": {"variable": "Filters_ex", "column": "ex"}},
                "chart_config": {"visual": {"columns": {"value": "size", "path": ["sym", "ex"], "label": None}}}}
        changes, missing = fix_columns(cell, self.COLS, SQL)
        self.assertEqual(missing, [])
        self.assertEqual(cell["formats"][0]["column"], "Price")
        self.assertEqual(cell["interactions"]["click"]["column"], "Exch")
        self.assertEqual(cell["chart_config"]["visual"]["columns"],
                         {"value": "size", "path": ["Symbol", "Exch"], "label": None})

    def test_missing_panel_role(self):
        cell = {"chart_config": {"visual": {"columns": {"value": "spreadBps"}}}}
        _, missing = fix_columns(cell, self.COLS, SQL)
        self.assertEqual(missing, ["spreadBps"])

    COLS = ["Time", "Symbol", "Exch", "Price", "size"]


class TestTree(unittest.TestCase):
    """A converted TreeView follows the level columns the translation returns."""

    def cc(self):
        opt = {"series": [{"type": "tree", "data": {"$rows": {"query": 0, "shape": "tree",
                                                              "path": ["root", "level1", "level2", "level3"],
                                                              "value": "size"}}}]}
        return {"custom_option_json": json.dumps(opt)}

    def test_deeper_and_shallower(self):
        cc = self.cc()
        self.assertEqual(fix_tree_path(cc, ["root", "level2", "level1", "level10", "size"]),
                         ["root", "level1", "level2", "level10"])
        self.assertEqual(json.loads(cc["custom_option_json"])["series"][0]["data"]["$rows"]["path"],
                         ["root", "level1", "level2", "level10"])

    def test_missing_levels_and_import_shape(self):
        self.assertEqual(fix_tree_path(self.cc(), ["id", "parent", "text"]), [])
        imported = {"custom": {"option": json.loads(self.cc()["custom_option_json"])}}
        self.assertEqual(fix_tree_path(imported, ["root", "level1", "size"]), ["root", "level1"])
        self.assertIsNone(fix_tree_path({"custom_option_json": '{"radar": {}}'}, ["root"]))


class TestDefaults(unittest.TestCase):
    def test_variables_and_note(self):
        variables = [{"name": "Filters_date", "value": "'2024-01-02'"}, {"name": "Filters_sym", "value": "'ZION'"}]
        note = ("**Parameters** (Variables popover):\n"
                "- `@Filters_date` = `'2024-01-02'` (DatePicker Date:, ViewState `Filters/date`, date)\n"
                "- `@Filters_sym` = `'ZION'` (Dropdown Symbol:, ViewState `Filters/sym`, symbol)")
        cells = [{"type": "markdown", "value": note}, {"type": "sql", "value": "SELECT @Filters_sym"}]
        set_defaults(variables, cells, {"Filters_date": "'2026-12-02'"})
        self.assertEqual(variables[0]["value"], "'2026-12-02'")
        self.assertEqual(variables[1]["value"], "'ZION'")
        self.assertIn("`@Filters_date` = `'2026-12-02'` (DatePicker", cells[0]["value"])
        self.assertIn("`@Filters_sym` = `'ZION'`", cells[0]["value"])
        self.assertEqual(cells[1]["value"], "SELECT @Filters_sym")


if __name__ == "__main__":
    unittest.main()
