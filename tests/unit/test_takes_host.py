"""Every script that takes --host gets kdbmig.json's host from `kdbmig run`.
A script left out would talk to localhost:9000, which may be another QuestDB
(cleanup --drop would then drop there)."""
import ast
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]


class TestTakesHost(unittest.TestCase):
    def test_all_host_scripts_listed(self):
        src = (ROOT / "plugin/bin/kdbmig").read_text()
        m = re.search(r"^TAKES_HOST = (\{.*?\})", src, re.M | re.S)
        listed = ast.literal_eval(m.group(1))
        takes = {p.stem for p in (ROOT / "plugin/scripts").glob("*.py")
                 if re.search(r"add_argument\(\s*[\"']--host[\"']", p.read_text())}
        self.assertTrue(takes)
        self.assertEqual(sorted(takes - listed), [], "scripts taking --host missing from TAKES_HOST")


if __name__ == "__main__":
    unittest.main()
