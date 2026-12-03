#!/usr/bin/env bash
# End to end test of the plugin scripts on the second synthetic export
# (month-partitioned order book with arrays, raw q epochs, q CSV with hard
# strings, durations, an empty table).
# Usage: bash tests/schema2/run.sh COPY_ROOT [HOST]
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
S="$ROOT/plugin/scripts"
CR="$1"
HOST="${2:-localhost:9000}"
FX="$CR/schema2"
UV="${UV:-uv}"
"$UV" run -q "$ROOT/tests/schema2/make_fixture.py" "$FX"
"$UV" run -q "$S/assess.py" --source "$FX/export" --copy-root "$CR" --meta "$FX/meta" \
  --stage-dir "$CR/kdbmig_stage2" --out "$FX/mig"
"$UV" run -q "$S/stage.py" --manifest "$FX/mig/manifest.json" --force
python3 -I "$S/load.py" --manifest "$FX/mig/manifest.json" --replace --host "$HOST"
"$UV" run -q "$S/verify_load.py" --manifest "$FX/mig/manifest.json" --host "$HOST"
python3 -I "$S/idioms.py" "$ROOT/tests/schema2/translations"
"$UV" run -q "$S/harness.py" --queries "$FX/queries.jsonl" \
  --translations "$ROOT/tests/schema2/translations" --reference "$FX/reference" \
  --params "$FX/params.json" --out "$FX/runs/test" --host "$HOST"
# every query passes except the q function call, which must be a SKIP
python3 -I -c "import json,sys; s=json.load(open('$FX/runs/test/summary.json')); sys.exit(0 if s.get('PASS')==s['total']-1 and s.get('SKIP')==1 else 1)"
"$UV" run -q "$S/replay.py" --manifest "$FX/mig/manifest.json" --tables book,executions \
  --from 2026-06-30T00:00 --to 2026-07-03T00:00 --host "$HOST"
echo "SCHEMA2 OK"
