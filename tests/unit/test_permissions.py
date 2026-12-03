"""permissions.py without a database: spec validation, the SQL plan, and
reading entitlements (groups expanded, other tables and unknown names left
out).

Run: uv run --with pyarrow==26.0.1 python3 tests/unit/test_permissions.py
"""
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "plugin" / "scripts"))
from permissions import SpecError, load_spec, plan, read_entitlements  # noqa: E402

SPEC = {
    "users": ["alice", "bob", "carol"],
    "service_accounts": ["risk_app"],
    "groups": {"desk_a": ["alice"], "desk_b": ["bob", "carol"]},
    "endpoints": {"desk_a": ["HTTP"], "desk_b": ["HTTP", "PGWIRE"], "risk_app": ["HTTP"]},
    "grants": [{"to": "desk_b", "select": ["quote", "trade_meta(sym, name)"]}],
    "rows": {"tables": {"trade": "sym"}, "to": ["desk_a", "desk_b", "risk_app"],
             "entitlements": {"file": "ents.csv", "principal": "who", "value": "sym", "table": "tbl"}},
    "unmapped": [{"rule": "no queries before 07:00", "reason": "no time-of-day rule"}],
}


def write(d, spec):
    p = Path(d) / "permissions.json"
    p.write_text(json.dumps(spec))
    return p


def main():
    with tempfile.TemporaryDirectory() as d:
        (Path(d) / "ents.csv").write_text(
            "who,tbl,sym\nalice,trade,AAPL\ndesk_b,trade,IBM\nrisk_app,trade,MSFT\nrisk_app,quote,MSFT\n"
            "mallory,trade,AAPL\n")
        spec = load_spec(write(d, SPEC))
        s = plan(spec)
        assert s[0] == "CREATE USER IF NOT EXISTS alice WITH NO PASSWORD", s[0]
        assert "ADD USER carol TO desk_b" in s and "GRANT HTTP, PGWIRE TO desk_b" in s
        assert "GRANT SELECT ON trade_meta(sym, name) TO desk_b" in s
        view = next(x for x in s if x.startswith("CREATE OR REPLACE VIEW rls_trade"))
        assert "sym IN (SELECT value FROM rls_my_entitlements WHERE table_name = 'trade')" in view, view
        assert "current_user()" in next(x for x in s if "VIEW rls_my_entitlements" in x)
        # principals before grants, the filter objects before the grants on them
        assert s.index("CREATE GROUP IF NOT EXISTS desk_b") < s.index("ADD USER bob TO desk_b")
        assert s.index(view) < s.index("GRANT SELECT ON rls_trade TO desk_a")
        assert not any(x.startswith("GRANT SELECT ON trade ") for x in s), "the base table is never granted"

        rows, unknown = read_entitlements(spec, Path(d))
        assert rows == [("alice", "trade", "AAPL"), ("bob", "trade", "IBM"), ("carol", "trade", "IBM"),
                        ("risk_app", "trade", "MSFT")], rows  # quote is not filtered, so its row is left out
        assert unknown == ["mallory"], unknown

        # a Parquet export directory (as capture writes it), no table column: rows apply to every filtered table
        import pyarrow as pa
        import pyarrow.parquet as pq
        (Path(d) / "export" / "perm_allowed").mkdir(parents=True)
        pq.write_table(pa.table({"user": ["alice", "desk_b"], "sym": ["AAPL", "IBM"]}),
                       Path(d) / "export" / "perm_allowed" / "part-000000.parquet")
        spec2 = load_spec(write(d, dict(SPEC, rows=dict(SPEC["rows"], tables={"trade": "sym", "quote": "sym"},
                                                       entitlements={"file": "export/perm_allowed",
                                                                     "principal": "user", "value": "sym"}))))
        rows, _ = read_entitlements(spec2, Path(d))
        assert rows == [("alice", "quote", "AAPL"), ("alice", "trade", "AAPL"), ("bob", "quote", "IBM"),
                        ("bob", "trade", "IBM"), ("carol", "quote", "IBM"), ("carol", "trade", "IBM")], rows

        for bad, why in ((dict(SPEC, groups={"g": ["nobody"]}), "member"),
                         (dict(SPEC, grants=[{"to": "eve", "select": ["x"]}]), "unknown principal"),
                         (dict(SPEC, grants=[{"to": "desk_a", "select": ["trade; DROP TABLE x"]}]), "not table"),
                         (dict(SPEC, users=["bad name"]), "name"),
                         (dict(SPEC, endpoints={"desk_a": ["FTP"]}), "not in")):
            try:
                load_spec(write(d, bad))
                raise AssertionError(f"accepted: {why}")
            except SpecError as e:
                assert why in str(e), (why, e)
    print("permissions: spec checks, plan order and entitlement expansion as expected")


if __name__ == "__main__":
    main()
