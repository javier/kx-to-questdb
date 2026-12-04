#!/usr/bin/env bash
# The plugin end to end against real q processes, run on PeachQ (an MIT
# implementation of q, github.com/peachq-org/peachq) instead of stand-ins:
#   gen.q   a date-partitioned HDB with a sym file (pq_trade, pq_quote) and
#           reference tables (pq_instr, pq_accounts, pq_ent)
#   hdb.q   the HDB over IPC with -U logins and an access handler: traders call
#           .api functions only, as lists, and see only their syms
#   tp.q    a tickerplant that publishes deterministic ticks and keeps its rows
# Steps: capture (discover, attach, references as admin and as alice, export,
# permissions, the listener with an exact restore), assess, stage, load,
# verify, the harness against the captured references; path C (the on-host
# capture script) loaded and validated the same way; then the bridge with a
# catch-up from the tickerplant, a restart and an end of day.
# PeachQ is not kdb+: its results are not ground truth for translations. This
# suite tests the plugin's protocol work (IPC, handlers, logins, HDB layout,
# tickerplant) against processes that behave like q.
# Usage: bash tests/peachq/run.sh COPY_ROOT [HOST] [Q]   (Q: PeachQ's q binary,
# default $PEACHQ, else q on the PATH). Tables pq_*. Ports 15010 and 15012.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
S="$ROOT/plugin/scripts"
T="$ROOT/tests/peachq"
CR="$1"
HOST="${2:-localhost:9000}"
Q="${3:-${PEACHQ:-q}}"
W="$CR/peachq_test"
UV="${UV:-uv}"
HDB=localhost:15012
TP=localhost:15010
rm -rf "$W"
mkdir -p "$W/listen"
cd "$W"

"$Q" "$T/gen.q" "$W/hdb"
"$Q" "$T/hdb.q" "$W/hdb" -p 15012 -U "$T/users.txt" < /dev/null > "$W/hdb.log" 2>&1 &
HDBPID=$!
"$Q" "$T/tp.q" -p 15010 < /dev/null > "$W/tp.log" 2>&1 &
TPPID=$!
trap 'kill $HDBPID $TPPID 2>/dev/null' EXIT
"$UV" run -q "$T/check.py" wait "$HDB"
"$UV" run -q "$T/check.py" wait "$TP"

export KDB_USER=admin KDB_PASSWORD=test-only-admin KDB_PASSWORD_ALICE=test-only-alice
cp "$T/queries.jsonl" "$W/queries.jsonl"
"$UV" run -q "$S/capture.py" discover --kdb "$HDB" --out "$W"
"$UV" run -q "$S/capture.py" attach --functions "$W/functions" --queries "$W/queries.jsonl"
"$UV" run -q "$S/capture.py" reference --kdb "$HDB" --queries "$W/queries.jsonl" --out "$W/reference"
"$UV" run -q "$S/capture.py" reference --kdb "$HDB" --queries "$W/queries.jsonl" --out "$W/reference_alice" \
  --as-user alice
"$UV" run -q "$S/capture.py" export --kdb "$HDB" --out "$W/export" --chunk 1500 --workers 2
"$UV" run -q "$S/capture.py" permissions --kdb "$HDB" --out "$W"
"$UV" run -q "$S/capture.py" listen start --kdb "$HDB" --log "$W/listen/kdbmig_listen.log" --seconds 60
# a call while the listener runs, so its log has an entitled user's call to check
"$UV" run -q "$S/capture.py" reference --kdb "$HDB" --queries "$W/queries.jsonl" --out "$W/reference_listened" \
  --as-user alice --ids daily
"$UV" run -q "$S/capture.py" listen stop --kdb "$HDB" --log "$W/listen/kdbmig_listen.log"
"$UV" run -q "$S/capture.py" listen fetch --kdb "$HDB" --log "$W/listen/kdbmig_listen.log" --out "$W/kdbmig_listen.log"
"$UV" run -q "$T/check.py" restored "$HDB"

"$UV" run -q --with pyarrow==26.0.1 python3 - "$W" <<'EOF'
import json, sys
from pathlib import Path
w = Path(sys.argv[1])
inv = json.loads((w / "inventory.json").read_text())
t = inv["tables"]
assert t["pq_trade"]["rows"] == 6000 and t["pq_trade"]["partitioned"], t["pq_trade"]
assert t["pq_quote"]["rows"] == 18000 and t["pq_quote"]["partitioned"], t["pq_quote"]
assert t["pq_accounts"]["rows"] == 3 and not t["pq_accounts"]["partitioned"], t["pq_accounts"]
assert {".api.daily", ".api.trades", ".api.last", ".risk.limits"} <= set(inv["functions"]), inv["functions"]
ref, al = w / "reference", w / "reference_alice"
assert sorted(p.stem for p in ref.glob("*.csv")) == ["count_by_date", "daily", "last", "limits", "trades_aapl"]
rows = lambda p: len(p.read_text().splitlines()) - 1
assert rows(ref / "daily.csv") == 5 and rows(al / "daily.csv") == 2, "alice sees her 2 syms"
assert rows(al / "trades_aapl.csv") == rows(ref / "trades_aapl.csv") == 400
assert (al / "limits.refused").read_text().strip() == "not permitted: .risk.limits"
assert (al / "count_by_date.refused").read_text().strip() == "use the .api functions"
lines = [json.loads(x) for x in (w / "kdbmig_listen.log").read_text().splitlines()]
assert any(x["ev"] == "pg" and x["u"] == "alice" and ".api.daily" in x["q"] for x in lines), "listener saw alice's call"
perm = json.loads((w / "permissions" / "found.json").read_text())
assert perm["users"] == ["admin", "alice", "bob"] and ".z.pg" in perm["handlers"], perm
print("capture outputs as expected")
EOF

printf '%s\n' '{"tables": {}}' > "$W/overrides.json"
"$UV" run -q "$S/assess.py" --source "$W/export" --copy-root "$CR" --meta "$W/meta" \
  --overrides "$W/overrides.json" --live pq_trade,pq_quote --out "$W/mig"
"$UV" run -q "$S/stage.py" --manifest "$W/mig/manifest.json" --force
python3 -I "$S/load.py" --manifest "$W/mig/manifest.json" --replace --host "$HOST"
"$UV" run -q "$S/verify_load.py" --manifest "$W/mig/manifest.json" --host "$HOST"
python3 -I "$S/idioms.py" "$T/translations"
"$UV" run -q "$S/harness.py" --queries "$W/queries.jsonl" --translations "$T/translations" \
  --reference "$W/reference" --out "$W/runs/test" --host "$HOST"
python3 -I -c "import json,sys; s=json.load(open('$W/runs/test/summary.json')); sys.exit(0 if s.get('PASS')==s['total'] else 1)"

# path C: the on-host script over the HDB directory, as run where there is no
# network path to kdb+. Its CSV export replaces the tables loaded over IPC and
# must verify and give the same results as the references captured over IPC
"$Q" "$S/q/kdbmig_capture.q" -db "$W/hdb" -out "$W/hostcap" < /dev/null
"$UV" run -q "$S/assess.py" --source "$W/hostcap/export" --copy-root "$CR" --meta "$W/hostcap/meta" \
  --overrides "$W/overrides.json" --live pq_trade,pq_quote --out "$W/hostcap/mig"
"$UV" run -q "$S/stage.py" --manifest "$W/hostcap/mig/manifest.json" --force
python3 -I "$S/load.py" --manifest "$W/hostcap/mig/manifest.json" --replace --host "$HOST"
"$UV" run -q "$S/verify_load.py" --manifest "$W/hostcap/mig/manifest.json" --host "$HOST"
"$UV" run -q "$S/harness.py" --queries "$W/queries.jsonl" --translations "$T/translations" \
  --reference "$W/reference" --out "$W/runs/hostcap" --host "$HOST"
python3 -I -c "import json,sys; s=json.load(open('$W/runs/hostcap/summary.json')); sys.exit(0 if s.get('PASS')==s['total'] else 1)"

# a segmented HDB (par.txt, partitions over two directories), captured over
# IPC and with the on-host script: same rows per partition either way, and
# the IPC export loads and verifies
"$Q" "$T/gen_seg.q" "$W/seg/root" "$W/seg/s1" "$W/seg/s2"
"$Q" "$T/serve.q" "$W/seg/root" -p 15013 < /dev/null > "$W/seg.log" 2>&1 &
SEGPID=$!
trap 'kill $HDBPID $TPPID $SEGPID 2>/dev/null' EXIT
"$UV" run -q "$T/check.py" wait localhost:15013
"$UV" run -q "$S/capture.py" discover --kdb localhost:15013 --out "$W/segcap"
"$UV" run -q "$S/capture.py" export --kdb localhost:15013 --out "$W/segcap/export" --chunk 60
"$Q" "$S/q/kdbmig_capture.q" -db "$W/seg/root" -out "$W/seghost" < /dev/null
kill $SEGPID
python3 -I - "$W" <<'EOF'
import json, sys
from pathlib import Path
w = Path(sys.argv[1])
want = {"2026.07.01": 100, "2026.07.02": 101, "2026.07.03": 102, "2026.07.06": 103}
ipc = json.loads((w / "segcap" / "inventory.json").read_text())["tables"]["seg_trade"]
assert ipc["partitioned"] and ipc["partitions"] == want and ipc["rows"] == 406, ipc
host = json.loads((w / "seghost" / "inventory.json").read_text())
assert host["partitions"] == sorted(want) and host["rows"][host["tables"].index("seg_trade")] == 406, host
csv = {p.parent.name: len(p.read_text().splitlines()) - 1 for p in (w / "seghost" / "export" / "seg_trade").glob("*/seg_trade.csv")}
assert csv == want, csv
print("segmented HDB: same partitions over IPC and on the host")
EOF
"$UV" run -q "$S/assess.py" --source "$W/segcap/export" --copy-root "$CR" --meta "$W/segcap/meta" \
  --out "$W/segcap/mig"
"$UV" run -q "$S/stage.py" --manifest "$W/segcap/mig/manifest.json" --force
python3 -I "$S/load.py" --manifest "$W/segcap/mig/manifest.json" --replace --host "$HOST"
"$UV" run -q "$S/verify_load.py" --manifest "$W/segcap/mig/manifest.json" --host "$HOST"

# the bridge: the tickerplant has been publishing since it started, so the
# day so far comes from its own tables (--catch-up-from), then live updates;
# publishing is paused before the bridge stops, so both sides hold the same rows
"$UV" run -q "$S/bridge.py" --tp "$TP" --catch-up-from "$TP" --tables pq_trade,pq_quote --manifest "$W/mig/manifest.json" \
  --state "$W/bridge_state.json" --host "$HOST" --max-seconds 6 &
BR=$!
sleep 3
"$UV" run -q "$T/check.py" tp "$TP" pause
wait $BR
"$UV" run -q "$T/check.py" snapshot "$TP" "$W/day1.json"
"$UV" run -q "$T/check.py" compare "$W/day1.json" "$HOST"

# a restart, then an end of day while the bridge runs: the first day stays
# complete and the next day starts from the tickerplant's .u.end
"$UV" run -q "$S/bridge.py" --tp "$TP" --catch-up-from "$TP" --tables pq_trade,pq_quote --manifest "$W/mig/manifest.json" \
  --state "$W/bridge_state.json" --host "$HOST" --max-seconds 7 &
BR=$!
"$UV" run -q "$T/check.py" tp "$TP" go
sleep 2
"$UV" run -q "$T/check.py" tp "$TP" pause
sleep 1
"$UV" run -q "$T/check.py" snapshot "$TP" "$W/day1.json"
"$UV" run -q "$T/check.py" tp "$TP" eod
"$UV" run -q "$T/check.py" tp "$TP" go
sleep 2
"$UV" run -q "$T/check.py" tp "$TP" pause
wait $BR
"$UV" run -q "$T/check.py" snapshot "$TP" "$W/day2.json"
"$UV" run -q "$T/check.py" compare "$W/day1.json" "$HOST"
"$UV" run -q "$T/check.py" compare "$W/day2.json" "$HOST"

# the shadow comparison of the parallel run: the same question to the
# tickerplant's day in q and to the bridged table in QuestDB, over a window
# the bridge state says QuestDB holds completely
"$UV" run -q "$S/shadow.py" --kdb "$TP" --queries "$T/shadow.jsonl" --translations "$T/shadow_translations" \
  --out "$W/shadow" --to 2026-07-05T09:30:01 --bridge-state "$W/bridge_state.json" --host "$HOST"
echo "PEACHQ OK"
