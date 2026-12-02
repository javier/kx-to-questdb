#!/usr/bin/env bash
# Load the TAQ export through the plugin's generic pipeline on the playground,
# then run both harness sets. Writes /data/harness/taq-generic.done or .failed.
set -uo pipefail
ROOT=/data/work/kx-to-questdb
S="$ROOT/plugin/scripts"
MIG=/data/taq/tiny/mig
UV="$HOME/.local/bin/uv"
M=/data/harness/taq-generic
rm -f "$M.done" "$M.failed"
fail() { echo "failed at $1" > "$M.failed"; exit 1; }
"$UV" run -q "$S/assess.py" --source /data/taq/tiny/parquet/rowgroup --copy-root /data/taq \
  --overrides "$ROOT/examples/taq/overrides.json" --out "$MIG" || fail assess
"$UV" run -q "$S/stage.py" --manifest "$MIG/manifest.json" --force || fail stage
python3 -I "$S/load.py" --manifest "$MIG/manifest.json" --replace || fail load
"$UV" run -q "$S/verify_load.py" --manifest "$MIG/manifest.json" --json "$MIG/verify.json" || fail verify
bash "$ROOT/examples/taq/run-harness.sh" v1
[ -f /data/harness/generic-v1/harness.done ] || fail harness-v1
bash "$ROOT/examples/taq/run-harness.sh" heldout-skill
[ -f /data/harness/generic-heldout-skill/harness.done ] || fail harness-heldout
date -u +%FT%TZ > "$M.done"
