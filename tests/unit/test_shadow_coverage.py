"""shadow.py --bridge-state compares only windows QuestDB fully holds, from
the coverage the bridge records: not before QuestDB is complete for the day,
not across a gap, and never on a day the bridge has no record of.

Run: uv run --with pyarrow==26.0.1 --with numpy==2.5.5 python3 tests/unit/test_shadow_coverage.py
"""
import datetime as dt
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "plugin" / "scripts"))
from shadow import covered  # noqa: E402

U = dt.timezone.utc


def t(h, m=0):
    return dt.datetime(2026, 7, 2, h, m, tzinfo=U)


def main():
    state = {"coverage": {"2026-07-02": {
        "trade": {"complete_from": "2026-07-02T09:30:00+00:00", "gaps": [["2026-07-02T11:00:00+00:00",
                                                                          "2026-07-02T11:05:00+00:00"]]},
        "quote": {"complete_from": "2026-07-02T09:31:00+00:00", "gaps": []}}}}
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "bridge_state.json"
        p.write_text(json.dumps(state))
        assert covered(p, t(10), t(10, 15))[1] is None                     # inside the coverage
        assert "only from" in covered(p, t(9, 30), t(9, 45))[1]           # quote is complete from 09:31
        assert covered(p, t(9, 31), t(9, 45))[1] is None
        assert "gap" in covered(p, t(10, 55), t(11, 1))[1]                # overlaps trade's gap
        assert covered(p, t(11, 5), t(11, 20))[1] is None                 # starts where the gap ends
        assert "no record" in covered(p, t(10) + dt.timedelta(days=1), t(11) + dt.timedelta(days=1))[1]
        state["coverage"]["2026-07-02"]["quote"]["complete_from"] = None  # no quote row yet
        p.write_text(json.dumps(state))
        assert "not received a row" in covered(p, t(10), t(10, 15))[1]
    print("shadow coverage: windows outside what the bridge wrote are not compared")


if __name__ == "__main__":
    main()
