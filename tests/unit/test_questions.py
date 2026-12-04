"""The README's question tables and the migrate skill's QUESTIONS.md must
hold the same rows, so the IDs the agent uses match what the user reads."""
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]


def rows(text):
    return [line for line in text.splitlines()
            if re.match(r"\| [A-Z]\d+ \|", line)]


class TestQuestions(unittest.TestCase):
    def test_same_rows(self):
        readme = (ROOT / "README.md").read_text()
        section = readme[readme.index("### What the agent will ask you"):]
        section = section[:section.index("\n---\n")]
        skill = (ROOT / "plugin/skills/migrate/QUESTIONS.md").read_text()
        self.assertTrue(rows(section))
        self.assertEqual(rows(section), rows(skill))

    def test_ids_unique(self):
        skill = (ROOT / "plugin/skills/migrate/QUESTIONS.md").read_text()
        ids = [r.split("|")[1].strip() for r in rows(skill)]
        self.assertEqual(len(ids), len(set(ids)))


if __name__ == "__main__":
    unittest.main()
