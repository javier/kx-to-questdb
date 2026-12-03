"""The idiom check flags generic SQL where QuestDB has its own construct,
accepts a justified exception, and never lets the 10.2 predicate-order bug
through.

Run: python3 tests/unit/test_idioms.py
"""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "plugin" / "scripts"))
import idioms  # noqa: E402


def rules(sql):
    return sorted(r for r, _ in idioms.check_sql(sql))


def main():
    # time buckets: SAMPLE BY, not timestamp_floor + GROUP BY
    assert rules("SELECT timestamp_floor('5m', time) b, sym, sum(size) FROM trade GROUP BY b, sym") == ["sample-by"]
    assert rules("SELECT time b, sym, sum(size) FROM trade SAMPLE BY 5m") == []
    # deriving q's date column with timestamp_floor('d') is not bucketing
    assert rules("SELECT CAST(timestamp_floor('d', time) AS DATE) AS date, * FROM trade") == []
    assert rules("SELECT timestamp_floor('d', time) d, count() FROM trade GROUP BY d") == []
    # last row per key: LATEST ON
    assert rules("WITH r AS (SELECT *, row_number() OVER (PARTITION BY sym ORDER BY time DESC) rn FROM q) "
                 "SELECT * FROM r WHERE rn = 1") == ["latest-on"]
    assert rules("SELECT sym, last(bid) bid, last(ask) ask FROM quote GROUP BY sym ORDER BY sym") == ["latest-on"]
    assert rules("SELECT sym, last(bid) bid, max(ask) ask FROM quote GROUP BY sym") == []
    # row_number for run ids (q's differ), not the last row per key: not flagged
    assert rules("WITH a AS (SELECT sym, price, row_number() OVER (PARTITION BY sym ORDER BY time) rn FROM t) "
                 "SELECT sum(CASE WHEN rn = 1 THEN 1 ELSE 0 END) FROM a") == []
    assert rules("SELECT sym, bid FROM quote LATEST ON time PARTITION BY sym") == []
    # ranges TICK can express
    assert rules("SELECT * FROM t WHERE ts >= '2026-07-01' AND ts < '2026-07-02'") == ["tick"]
    assert rules("SELECT * FROM t WHERE ts IN '2026-07-01'") == []
    assert rules("SELECT * FROM t WHERE a >= '2026-07-01' AND b < '2026-07-02'") == []
    # the 10.2 predicate-order bug: = before IN (SELECT ...) on the same column
    assert rules("SELECT count() FROM trade WHERE sym = 'IBM' AND sym IN (SELECT sym FROM instr)") == ["predicate-order"]
    assert rules("SELECT count() FROM trade WHERE sym IN (SELECT sym FROM instr) AND sym = 'IBM'") == []
    assert rules("-- sym = 'IBM' and sym IN (SELECT ...) in a comment only\nSELECT 1") == []
    # Python ports: binds, not formatted values
    assert [r for r, _ in idioms.check_py('db.query(f"SELECT * FROM t WHERE d = \'{d}\'")')] == ["bind"]
    assert [r for r, _ in idioms.check_py('db.query("SELECT * FROM t WHERE d = $1", [d])')] == []
    assert [r for r, _ in idioms.check_py('X = """SELECT sym, last(p) FROM t GROUP BY sym"""')] == ["latest-on"]
    assert [r for r, _ in idioms.check_py("for _, row in df.iterrows():\n    x = row['p']")] == ["row-loop"]
    assert [r for r, _ in idioms.check_py("v = df.loc[i, 'p']")] == ["row-loop"]
    assert [r for r, _ in idioms.check_py("for p in t.column('p').to_pylist():\n    s += p")] == []
    # a justified exception is reported, not failed; predicate-order stays an error
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "q1.sql"
        f.write_text("-- idiom: buckets merge across dates, which SAMPLE BY cannot do\n"
                     "SELECT timestamp_floor('15m', ts) m, sum(q) FROM e GROUP BY m")
        assert [r["status"] for r in idioms.check_file(f)] == ["justified"]
        f.write_text("-- idiom: none\nSELECT * FROM t WHERE s = 'a' AND s IN (SELECT s FROM k)")
        assert [r["status"] for r in idioms.check_file(f)] == ["error"]
    print("idioms: SAMPLE BY, LATEST ON, TICK, binds and the predicate-order error as expected")


if __name__ == "__main__":
    main()
