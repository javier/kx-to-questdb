#!/usr/bin/env bash
# Build the synthetic TAQ week and load it the way the TAQ migration in
# examples/taq was loaded: KX's taqToParquet converter (row groups per
# symbol), then the plugin's assess, stage, load and verify_load with
# examples/taq/overrides.json. Exits non-zero if any step fails.
#
# Usage: bash load.sh NYSETAQBENCHMARKS COPY_ROOT [HOST]
#   NYSETAQBENCHMARKS  a checkout of KxSystems/NYSETAQBenchmarks (Apache 2.0)
#   COPY_ROOT          local path of QuestDB's cairo.sql.copy.root
#   HOST               QuestDB HTTP endpoint (default localhost:9000)
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../../.." && pwd)"
S="$ROOT/plugin/scripts"
NYSE="$1"
CR="$2"
HOST="${3:-localhost:9000}"
W="$CR/taqdesk"
UV="${UV:-uv}"
rm -rf "$W"
python3 -I "$HERE/make_taq_psv.py" "$W/psv"
for d in 20261214 20261215 20261216 20261217 20261218; do
  SYMBOLSTOREDAS=ROWGROUP "$UV" run -q "$NYSE/pysrc/taqToParquet/main.py" \
    -date "$d" -src "$W/psv" -dst "$W/parquet/rowgroup" | tail -1
done
"$UV" run -q "$S/assess.py" --source "$W/parquet/rowgroup" --copy-root "$CR" \
  --overrides "$ROOT/examples/taq/overrides.json" --out "$W/mig"
"$UV" run -q "$S/stage.py" --manifest "$W/mig/manifest.json" --force
python3 -I "$S/load.py" --manifest "$W/mig/manifest.json" --replace --host "$HOST"
"$UV" run -q "$S/verify_load.py" --manifest "$W/mig/manifest.json" --host "$HOST" --json "$W/mig/verify.json"
python3 -I -c "import sys; t = open(sys.argv[1]).read().replace(sys.argv[2], 'COPY_ROOT'); open(sys.argv[3], 'w').write(t)" \
  "$W/mig/assessment.md" "$CR" "$HERE/assessment.md"
echo "TAQ DESK LOADED"
