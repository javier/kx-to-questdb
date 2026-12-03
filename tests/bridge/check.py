# /// script
# requires-python = ">=3.12"
# dependencies = ["questdb==6.1.0", "pyarrow==26.0.1", "numpy==2.5.5"]
# ///
"""The bridge's result: QuestDB holds exactly the published rows of both
live days (timestamps = .u.d + time of day, across the end of day), and the
day of history loaded before is untouched."""
import json
import sys

import questdb

W, HOST = sys.argv[1], sys.argv[2]
STATE = sys.argv[3] if len(sys.argv) > 3 else f"{W}/state.json"
exp = json.load(open(f"{W}/expected.json"))
cols = {"brt_trade": "sym, price, size, side", "brt_quote": "sym, bid, ask, bsize, asize"}
with questdb.connect(f"ws::addr={HOST};") as db:
    for t, c in cols.items():
        got = db.query(f"SELECT time::long ns, {c} FROM {t} WHERE time >= '2026-07-02' ORDER BY time, sym"
                       ).to_arrow().to_pylist()
        rows = [list(r.values()) for r in got]
        want = sorted(exp[t], key=lambda r: (r[0], r[1]))
        assert rows == want, (t, rows[:3], want[:3], len(rows), len(want))
        hist = db.query(f"SELECT count() n FROM {t} WHERE time IN '2026-07-01'").to_arrow().to_pylist()[0]["n"]
        assert hist == 5, (t, hist)
        days = db.query(f"SELECT timestamp_floor('d', time) d, count() n FROM {t} WHERE time >= '2026-07-02' "
                        f"ORDER BY d").to_arrow().to_pylist()
        print(t, "live rows per day:", [(str(d["d"])[:10], d["n"]) for d in days])
state = json.load(open(STATE))
assert state["clean_stop"] and state["date"] == "2026-07-03", state
print("bridge: every published row in QuestDB, both days, history untouched")
