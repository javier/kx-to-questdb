"""Migration journal checks: records, kdbmig's collection of script output,
user and agent decisions, and the rendered log. No QuestDB needed.

Run: uv run --with pyarrow==26.0.1 --with numpy==2.5.5 python3 tests/unit/test_journal.py
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "plugin" / "scripts"))
from kdbmig import journal  # noqa: E402

import pyarrow as pa  # noqa: E402
import pyarrow.parquet as pq  # noqa: E402

KDBMIG = ROOT / "plugin" / "bin" / "kdbmig"


def kdbmig(cfg, *args):
    r = subprocess.run([sys.executable, str(KDBMIG), "--config", str(cfg), *args],
                       capture_output=True, text=True)
    return r.returncode, r.stdout, r.stderr


def main():
    for bad in ({"actor": "robot"}, {"subject": "spaceship:x"}):
        try:
            journal.entry("s", "a", **bad)
            raise AssertionError(bad)
        except ValueError:
            pass

    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        # KDBMIG_JOURNAL: a script run by hand with the variable set appends directly
        os.environ["KDBMIG_JOURNAL"] = str(d / "direct.jsonl")
        journal.record("load", "load table", subject="table:t", status="loaded")
        del os.environ["KDBMIG_JOURNAL"]
        assert journal.read(d / "direct.jsonl")[0]["subject"] == "table:t"

        # kdbmig run: a real script (assess) on a tiny export; journal lines leave the output
        root = d / "copy_root"
        (root / "export" / "trade").mkdir(parents=True)
        pq.write_table(pa.table({"time": pa.array([1, 2, 3], pa.timestamp("ns")),
                                 "sym": pa.array(["a", "b", "a"]), "px": [1.0, 2.0, 3.0]}),
                       root / "export" / "trade" / "part-0.parquet")
        mig = d / "mig"
        mig.mkdir()
        cfg = mig / "kdbmig.json"
        cfg.write_text('{"host": "localhost:9000"}\n')
        code, out, err = kdbmig(cfg, "run", "assess", "--source", str(root / "export"), "--copy-root",
                                str(root), "--date", "2026-07-01", "--out", str(mig))
        assert code == 0, err
        assert journal.MARK.strip() not in out, "journal lines leaked into the output"
        entries = journal.read(mig / "journal.jsonl")
        actions = [(e["step"], e["action"]) for e in entries]
        assert actions[0] == ("assess", "run started") and actions[-1] == ("assess", "run finished"), actions
        plan = next(e for e in entries if e["action"] == "planned table")
        assert plan["subject"] == "table:trade" and plan["output"]["designated"] == "time", plan
        assert plan["run"] == entries[0]["subject"].split(":", 1)[1] and len(plan["scripts"]) == 12
        assert entries[-1]["status"] == "ok" and entries[-1]["evidence"]["journal_entries"] == 1

        # decisions by the user and the agent
        code, _, err = kdbmig(cfg, "journal", "add", "--step", "assess", "--action", "PARTITION BY DAY",
                              "--actor", "user", "--subject", "table:trade", "--note", "mirror the HDB")
        assert code == 0, err
        (mig / "q1.sql").write_text("-- added ORDER BY sym, time: q table order\nSELECT * FROM trade\n")
        code, _, err = kdbmig(cfg, "journal", "add", "--step", "translate", "--action", "translate",
                              "--actor", "agent", "--subject", "query:q1", "--input", "select from trade",
                              "--output-file", str(mig / "q1.sql"))
        assert code == 0, err
        code, _, _ = kdbmig(cfg, "journal", "add", "--step", "x", "--action", "y", "--actor", "robot")
        assert code != 0

        # render
        code, out, err = kdbmig(cfg, "journal", "render")
        assert code == 0, err
        log = (mig / "MIGRATION_LOG.md").read_text()
        for want in ("## Tables", "### `trade`", "**user decision**", "mirror the HDB", "## Queries",
                     "```sql\n    -- added ORDER BY sym, time", "| `table:trade` | planned |"):
            assert want in log, want
    print("journal: records, kdbmig run collection, decisions and rendering as expected")


if __name__ == "__main__":
    main()
