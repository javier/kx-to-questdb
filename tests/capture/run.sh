#!/usr/bin/env bash
# End to end test from capture: a stand-in kdb+ (fake_kdb.py, no q) serves a
# small HDB over IPC; capture discovers, attaches function source, captures
# references and exports; then assess, stage, load, verify_load and the
# harness run on what capture wrote. Run where QuestDB's copy root is
# writable; tables are cap_trade and cap_ref.
# Usage: bash tests/capture/run.sh COPY_ROOT [HOST]
# Exit 0 only if every step passes.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
S="$ROOT/plugin/scripts"
T="$ROOT/tests/capture"
CR="$1"
HOST="${2:-localhost:9000}"
W="$CR/capture_test"
UV="${UV:-uv}"
rm -rf "$W"
mkdir -p "$W"
"$UV" run -q --with numpy==2.5.5 python3 "$T/fake_kdb.py" "$W/port" &
FAKE=$!
trap 'kill $FAKE 2>/dev/null' EXIT
for _ in $(seq 1 100); do [ -s "$W/port" ] && break; sleep 0.1; done
KDB="127.0.0.1:$(cat "$W/port")"
cp "$T/queries.jsonl" "$W/queries.jsonl"

"$UV" run -q "$S/capture.py" discover --kdb "$KDB" --out "$W"
"$UV" run -q "$S/capture.py" attach --functions "$W/functions" --queries "$W/queries.jsonl"
"$UV" run -q "$S/capture.py" reference --kdb "$KDB" --queries "$W/queries.jsonl" --out "$W/reference"
# per-user references (an entitled user's own view): the password comes only from the environment
KDB_PASSWORD_ALICE=test-only "$UV" run -q "$S/capture.py" reference --kdb "$KDB" --queries "$W/queries.jsonl" \
  --out "$W/reference_alice" --ids n_by_sym --as-user alice
[ -s "$W/reference_alice/n_by_sym.csv" ] || { echo "no per-user reference"; exit 1; }
# a call to a named function goes as a list (what entitlement handlers admit); a refusal is recorded
cp "$T/queries_user.jsonl" "$W/queries_user.jsonl"
KDB_PASSWORD_ALICE=test-only "$UV" run -q "$S/capture.py" reference --kdb "$KDB" --queries "$W/queries_user.jsonl" \
  --out "$W/reference_alice_calls" --as-user alice
cmp -s "$W/reference_alice_calls/vwap_pair.csv" "$W/reference/vwap_pair.csv" || { echo "list-form call differs"; exit 1; }
grep -qx "not permitted: .risk.adj" "$W/reference_alice_calls/risk_adj.refused" || { echo "refusal not recorded"; exit 1; }
[ -s "$W/reference_alice_calls/n_by_sym.csv" ] || { echo "text query as user failed"; exit 1; }
if "$UV" run -q "$S/capture.py" reference --kdb "$KDB" --queries "$W/queries.jsonl" --out "$W/reference_bob" \
    --ids n_by_sym --as-user bob 2>/dev/null; then echo "--as-user without its password must fail"; exit 1; fi
"$UV" run -q "$S/capture.py" export --kdb "$KDB" --out "$W/export" --chunk 100 --workers 3
# resume: lose two pages and damage a third, as an interrupted export would; a rerun fetches only those
rm "$W/export/cap_trade/2026.07.01/part-000003.parquet" "$W/export/cap_trade/2026.07.02/part-000014.parquet"
printf 'not parquet' > "$W/export/cap_trade/2026.07.02/part-000007.parquet"
OUT="$("$UV" run -q "$S/capture.py" export --kdb "$KDB" --out "$W/export" --chunk 100 --workers 3)"
echo "$OUT"
echo "$OUT" | grep -q "3 pages fetched, 30 kept" || { echo "resume fetched the wrong pages"; exit 1; }
# access control: user names of the -U file, custom handlers; a namespaced entitlement table
"$UV" run -q "$S/capture.py" permissions --kdb "$KDB" --out "$W"
"$UV" run -q "$S/capture.py" export --kdb "$KDB" --out "$W/export" --tables .perm.allowed
# one day only (a refill after an outage of the bridge)
"$UV" run -q "$S/capture.py" export --kdb "$KDB" --out "$W/export_day" --tables cap_trade --partitions 2026.07.02

"$UV" run -q --with pyarrow==26.0.1 python3 -I - "$W" <<'EOF'
import json, sys
from pathlib import Path
w = Path(sys.argv[1])
inv = json.loads((w / "inventory.json").read_text())
import pyarrow.parquet as pq
t, r, s = inv["tables"]["cap_trade"], inv["tables"]["cap_ref"], inv["tables"]["cap_splay"]
assert t["rows"] == 3000 and t["partitioned"] and t["partition_field"] == "date", t
assert t["partitions"] == {"2026.07.01": 1500, "2026.07.02": 1500, "2026.07.03": 0}, t["partitions"]
assert r["rows"] == 3 and not r["partitioned"] and s["rows"] == 6 and not s["partitioned"], (r, s)
assert sorted(inv["functions"]) == [".risk.adj", "vwap"], inv["functions"]
q = {x["id"]: x for x in map(json.loads, (w / "queries.jsonl").read_text().splitlines())}
assert ".risk.adj:" in q["vwap_pair"]["functions"] and "vwap:" in q["vwap_pair"]["functions"], q["vwap_pair"]
assert "functions" not in q["ref_names"]
assert len(list((w / "reference").glob("*.csv"))) == 6
assert q["last_px_by_sym"]["result"] == "key_value" and "result" not in q["n_by_sym"], q["last_px_by_sym"]
pages = sorted(p.name for p in (w / "export" / "cap_trade" / "2026.07.01").glob("*.parquet"))
assert len(pages) == 15 and pages[0] == "part-000000.parquet" and pages[-1] == "part-000014.parquet", pages
# the empty latest partition has the same schema as the others, though meta types no list column there
files = sorted((w / "export" / "cap_trade").rglob("*.parquet"))
schemas = {str(pq.ParquetFile(f).schema_arrow) for f in files}
assert len(schemas) == 1, schemas
assert pq.ParquetFile(w / "export" / "cap_trade" / "2026.07.03" / "part-000000.parquet").metadata.num_rows == 0
perm = json.loads((w / "permissions" / "found.json").read_text())
assert perm["users"] == ["alice", "bob", "carol"] and perm["user_file"].startswith("-U "), perm
assert perm["handlers"] == [".z.pg"] and perm["builtin"] == [".z.ph"], perm
assert "exec user from .perm.allowed" in (w / "permissions" / "handlers" / "z.pg.q").read_text()
assert pq.read_table(w / "export" / "perm_allowed" / "part-000000.parquet").num_rows == 3
assert sorted(p.name for p in (w / "export_day" / "cap_trade").iterdir()) == ["2026.07.02"]
assert sum(pq.read_table(f).num_rows for f in (w / "export_day").rglob("*.parquet")) == 1500
print("capture outputs as expected")
EOF

"$UV" run -q "$S/assess.py" --source "$W/export" --copy-root "$CR" --meta "$W/meta" \
  --date 2026-07-01 --out "$W/mig"
"$UV" run -q "$S/stage.py" --manifest "$W/mig/manifest.json" --force
python3 -I "$S/load.py" --manifest "$W/mig/manifest.json" --replace --host "$HOST"
"$UV" run -q "$S/verify_load.py" --manifest "$W/mig/manifest.json" --host "$HOST"
python3 -I "$S/idioms.py" "$T/translations"
"$UV" run -q "$S/harness.py" --queries "$W/queries.jsonl" --translations "$T/translations" \
  --reference "$W/reference" --out "$W/runs/test" --host "$HOST"
python3 -I -c "import json,sys; s=json.load(open('$W/runs/test/summary.json')); sys.exit(0 if s.get('PASS')==s['total'] else 1)"
# shadow comparison over a fixed window: no drift; then a row QuestDB has and kdb+ does not: drift, exit 1
"$UV" run -q "$S/shadow.py" --kdb "$KDB" --queries "$T/shadow.jsonl" --translations "$T/shadow_translations" \
  --out "$W/shadow" --to 2026-07-02T12:00 --host "$HOST"
curl -sS -o /dev/null -G --data-urlencode \
  "query=INSERT INTO cap_trade (time, sym, price) VALUES ('2026-07-02T10:00:00.000000Z', 'IBM', 1.0)" "http://$HOST/exec"
curl -sS -o /dev/null -G --data-urlencode "query=SELECT wait_wal_table('cap_trade')" "http://$HOST/exec"
if OUT="$("$UV" run -q "$S/shadow.py" --kdb "$KDB" --queries "$T/shadow.jsonl" \
    --translations "$T/shadow_translations" --out "$W/shadow" --to 2026-07-02T12:00 --host "$HOST")"; then
  echo "$OUT"; echo "shadow missed the drift"; exit 1
fi
echo "$OUT"
[ "$(echo "$OUT" | grep -c '^DRIFT')" = 2 ] || { echo "expected both queries to drift"; exit 1; }
[ "$(wc -l < "$W/shadow/history.jsonl")" -eq 2 ] || { echo "history.jsonl should have two runs"; exit 1; }
# schema.sql: replayable (export_schema replays every table, exit 1 if one fails), keyword
# columns quoted, no scratch object: make one, it must be left out
curl -sS -o /dev/null -G --data-urlencode "query=CREATE TABLE IF NOT EXISTS kdbmig_cap_scratch (ts TIMESTAMP, x INT) TIMESTAMP(ts) PARTITION BY DAY" "http://$HOST/exec"
"$UV" run -q "$S/export_schema.py" --out "$W/schema.sql" --host "$HOST"
python3 -I - "$W/schema.sql" <<'EOF'
import sys
t = open(sys.argv[1]).read()
for x in ("CREATE TABLE 'cap_trade'", "CREATE TABLE 'cap_ref'", "SHOW CREATE DATABASE INCLUDE ALL",
          "replayed under a scratch name", '"as_of" TIMESTAMP', 'timestamp("as_of")'):
    assert x in t, x
assert "CREATE TABLE 'kdbmig_" not in t and "kdbmig_cap_scratch" in t.split("\n\n")[0], "scratch object not left out"
EOF
python3 -I "$S/cleanup.py" --host "$HOST" --drop
echo "CAPTURE OK"
