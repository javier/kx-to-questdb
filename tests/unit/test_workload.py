"""workload.py checks on a hand-written listener log (the format
kdbmig_listen.q writes). No kdb+ or QuestDB needed.

Run: python3 tests/unit/test_workload.py
"""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "plugin" / "scripts"))
from workload import template  # noqa: E402

SCRIPT = ROOT / "plugin" / "scripts" / "workload.py"


def ev(ts, ev, w, u, a, q="", ms=None, err=""):
    return {"ts": ts, "ev": ev, "w": w, "u": u, "a": a, "q": q, "ms": ms, "err": err}


def log():
    t = "2026-07-01T09:%02d:00.000000000"
    out = [ev(t % 0, "start", None, "", "0.0.0.0")]
    # a feed handler: opens, publishes asynchronously (data summarised by the listener)
    out.append(ev(t % 1, "po", 7, "feed", "10.0.0.5"))
    out += [ev(t % 1, "ps", 7, "feed", "10.0.0.5", ".u.upd[`trade;<0 9>]", 0.01) for _ in range(20)]
    # a subscriber
    out.append(ev(t % 2, "po", 8, "rdb", "10.0.0.6"))
    out.append(ev(t % 2, "pg", 8, "rdb", "10.0.0.6", ".u.sub[`trade;`]", 0.2))
    # two analysts: the same query with other dates and symbols, plus a call and an error
    out.append(ev(t % 3, "po", 9, "alice", "10.0.0.7"))
    for d, s in (("2026.07.01", "`IBM"), ("2026.07.02", "`MSFT"), ("2026.07.02", "`IBM")):
        out.append(ev(t % 4, "pg", 9, "alice", "10.0.0.7",
                      f"select last price by sym from trade where date={d}, sym={s}", 3.5))
    out.append(ev(t % 5, "pg", 9, "alice", "10.0.0.7", "vwap[`AAPL`MSFT;2026.07.02]", 12.0))
    out.append(ev(t % 6, "pg", 9, "alice", "10.0.0.7", "select from trade2 where x1>10", 1.0, "type"))
    out.append(ev(t % 7, "pc", 9, "alice", "10.0.0.7"))
    out.append(ev(t % 8, "po", 9, "bob", "10.0.0.8"))  # the handle number is reused by another user
    out.append(ev(t % 8, "pg", 9, "bob", "10.0.0.8",
                  "select last price by sym from trade where date=2026.07.03, sym=`AAPL", 2.5))
    return out


def main():
    tpl, params = template("select from trade2 where x1>10, date in 2026.07.01 2026.07.02, s=`a`b, n=\"x y\"")
    assert "trade2" in tpl and "x1>" in tpl, tpl  # identifiers keep their digits
    assert [k for k, _ in params] == ["num", "date", "date", "sym", "str"], params
    tpl2, _ = template("select from trade2 where x1>99, date in 2026.07.05 2026.07.06, s=`c, n=\"z\"")
    assert tpl == tpl2, (tpl, tpl2)

    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        (d / "listen.log").write_text("".join(json.dumps(e) + "\n" for e in log()))
        r = subprocess.run([sys.executable, str(SCRIPT), "report", "--logs", str(d / "listen.log"),
                            "--out", str(d / "w")], capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        rows = [json.loads(x) for x in (d / "w" / "candidates.jsonl").read_text().splitlines()]
        by_kind = {}
        for row in rows:
            by_kind.setdefault(row["kind"], []).append(row)
        assert len(by_kind["publish"]) == 1 and by_kind["publish"][0]["count"] == 20, by_kind["publish"]
        assert len(by_kind["subscribe"]) == 1
        last = [x for x in by_kind["query"] if x["template"].startswith("select last price")]
        assert len(last) == 1 and last[0]["count"] == 4 and set(last[0]["users"]) == {"alice", "bob"}, last
        assert last[0]["distinct_params"] == {"p1": 3, "p2": 3}, last[0]["distinct_params"]
        bad = [x for x in by_kind["query"] if "trade2" in x["template"]]
        assert bad[0]["errors"] == 1 and bad[0]["error_examples"] == ["type"], bad
        assert by_kind["call"][0]["id"] == "vwap_1"

        clients = {c["user"]: c for c in json.loads((d / "w" / "clients.json").read_text())}
        assert clients["feed"]["roles"] == ["publisher"], clients["feed"]
        assert clients["rdb"]["roles"] == ["subscriber"], clients["rdb"]
        assert clients["alice"]["roles"] == ["query client"] and clients["alice"]["errors"] == 1
        assert clients["bob"]["address"] == "10.0.0.8" and clients["bob"]["sync"] == 1

        r = subprocess.run([sys.executable, str(SCRIPT), "select", "--candidates", str(d / "w" / "candidates.jsonl"),
                            "--min-count", "2", "--out", str(d / "queries.jsonl")], capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        chosen = [json.loads(x) for x in (d / "queries.jsonl").read_text().splitlines()]
        assert [c["id"] for c in chosen] == [last[0]["id"]], chosen  # publishes are never selected as queries
        assert "WORKLOAD" not in r.stdout
        assert "| feed | 10.0.0.5 | publisher |" in (d / "w" / "WORKLOAD.md").read_text()
    print("workload: templating, shapes, client roles and selection as expected")


if __name__ == "__main__":
    main()
