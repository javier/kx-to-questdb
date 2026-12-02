#!/usr/bin/env bash
# Run the generic plugin harness on the TAQ benchmark (playground layout).
# Writes $OUT/harness.done or $OUT/harness.failed (watch with scripts/waitfor.sh).
# Usage: bash run-harness.sh TRANSLATIONS_NAME [IDS]   e.g. bash run-harness.sh v1
set -uo pipefail
NAME="$1"
IDS="${2:-}"
ROOT=/data/work/kx-to-questdb
NYSE=/data/work/NYSETAQBenchmarks
REF="${REF:-DuckDB_qsem}"
REFDIR="/data/taq/tiny/reference/20260701/output/$REF"
QMETA="$NYSE/artifacts/queries/inmemory/querymeta.psv"
case "$NAME" in
  heldout-*)
    REFDIR="/data/taq/tiny/reference/20260701/heldout/output"
    QMETA="$ROOT/heldout/querymeta.psv" ;;
esac
PARAMS=/data/harness/taq-params.json
python3 -I "$ROOT/examples/taq/make_params.py" "$NYSE/artifacts/parameters/tiny" 2026-07-01 "$PARAMS"
OUT="/data/harness/generic-$NAME${HINT:+-$HINT}${REFTAG:-}"
mkdir -p "$OUT"
rm -f "$OUT/harness.done" "$OUT/harness.failed"
ARGS=()
# 62 sums a real column: q returns a real (single precision accumulation),
# DuckDB's reference sums in double, so they agree only to float32 tolerance
case "$NAME" in heldout-*) ;; *) ARGS+=(--float-rel 62=1e-4) ;; esac
[ -n "$IDS" ] && ARGS+=(--ids "$IDS")
[ -n "${HINT:-}" ] && ARGS+=(--hint "$HINT")
if "${UV:-$HOME/.local/bin/uv}" run -q "$ROOT/plugin/scripts/harness.py" \
    --queries "$QMETA" \
    --translations "$ROOT/translations/$NAME.psv" \
    --reference "$REFDIR" --ref-pattern "queryoutput_{id}.csv" \
    --params "$PARAMS" --out "$OUT" "${ARGS[@]}"; then
  date -u +%FT%TZ > "$OUT/harness.done"
else
  echo "exit $?" > "$OUT/harness.failed"
fi
