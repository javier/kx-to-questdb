#!/usr/bin/env bash
# End to end test of the plugin scripts on a synthetic, non-TAQ kdb+ export:
# fixture -> assess -> stage -> load -> verify_load -> harness -> replay.
# Run where QuestDB's copy root is writable.
# Usage: bash tests/synthetic/run.sh COPY_ROOT [HOST]
#   COPY_ROOT  local path of QuestDB's cairo.sql.copy.root
#   HOST       QuestDB HTTP endpoint (default localhost:9000)
# Exit 0 only if every step passes.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
S="$ROOT/plugin/scripts"
CR="$1"
HOST="${2:-localhost:9000}"
FX="$CR/synthetic"
UV="${UV:-uv}"
"$UV" run -q "$ROOT/tests/synthetic/make_fixture.py" "$FX"
# fx is exported sym-major (parted on sym): rewrite it in time order, as a large table would be
printf '%s\n' '{"tables": {"fx": {"time_order": true}}}' > "$FX/overrides.json"
"$UV" run -q "$S/assess.py" --source "$FX/export" --copy-root "$CR" --meta "$FX/meta" \
  --date 2026-07-01 --overrides "$FX/overrides.json" --out "$FX/mig"
"$UV" run -q "$S/stage.py" --manifest "$FX/mig/manifest.json" --force
python3 -I "$S/load.py" --manifest "$FX/mig/manifest.json" --replace --host "$HOST"
"$UV" run -q "$S/verify_load.py" --manifest "$FX/mig/manifest.json" --host "$HOST"
python3 -I "$S/idioms.py" "$ROOT/tests/synthetic/translations"
"$UV" run -q "$S/harness.py" --queries "$FX/queries.jsonl" \
  --translations "$ROOT/tests/synthetic/translations" --reference "$FX/reference" \
  --params "$FX/params.json" --out "$FX/runs/test" --host "$HOST"
python3 -I -c "import json,sys; s=json.load(open('$FX/runs/test/summary.json')); sys.exit(0 if s.get('PASS')==s['total'] else 1)"
"$UV" run -q "$S/replay.py" --manifest "$FX/mig/manifest.json" --tables fx,orders,ticks \
  --from 2026-07-01T08:00 --to 2026-07-02T12:00 --host "$HOST"
# replay's live tables are scratch objects (kdbmig_rt_*): cleanup lists and drops exactly those
OUT="$(python3 -I "$S/cleanup.py" --host "$HOST" --drop)"
echo "$OUT"
for t in fx orders ticks; do
  echo "$OUT" | grep -q "^TABLE kdbmig_rt_$t$" || { echo "cleanup missed kdbmig_rt_$t"; exit 1; }
done
python3 -I "$S/cleanup.py" --host "$HOST" | grep -q "no kdbmig_ objects" || { echo "scratch objects left"; exit 1; }
# a write-back port still aimed at its validation copy must be reported before handover
mkdir -p "$FX/ports_check"
printf '%s\n' 'TABLE = "kdbmig_riskEod"' > "$FX/ports_check/risk_eod.py"
if OUT="$(python3 -I "$S/cleanup.py" --host "$HOST" --translations "$FX/ports_check")"; then
  echo "cleanup did not fail on a port aimed at kdbmig_riskEod"; exit 1
fi
echo "$OUT" | grep -q "^PORT risk_eod.py still writes to kdbmig_riskEod" || { echo "$OUT"; exit 1; }
echo "SYNTHETIC OK"
