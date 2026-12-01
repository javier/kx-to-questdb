#!/usr/bin/env bash
# Run the validation harness on the playground for one translation file.
# Writes <out>/harness.done or <out>/harness.failed (use waitfor.sh).
# Usage: bash run-harness.sh TRANSLATIONS_NAME [IDX_FILTER]
#   e.g. bash run-harness.sh smoke 1-4
set -uo pipefail
NAME="$1"
IDX="${2:-}"
SIZE="${SIZE:-tiny}"
DATADATE="${DATADATE:-20260701}"
ROOT=/data/work/kx-to-questdb
NYSE=/data/work/NYSETAQBenchmarks
REF="${REF:-DuckDB_qsem}"
REFDIR="/data/taq/$SIZE/reference/$DATADATE/output/$REF"
QMETA="$NYSE/artifacts/queries/inmemory/querymeta.psv"
# Held-out set: translation files named heldout-*
case "$NAME" in
  heldout-*)
    REFDIR="/data/taq/$SIZE/reference/$DATADATE/heldout/output"
    QMETA="$ROOT/heldout/querymeta.psv" ;;
esac
OUT="/data/harness/$NAME${HINT:+-$HINT}${REFTAG:-}"
mkdir -p "$OUT"
rm -f "$OUT/harness.done" "$OUT/harness.failed"
ARGS=()
[ -n "$IDX" ] && ARGS+=(--idx "$IDX")
[ -n "${HINT:-}" ] && ARGS+=(--hint "$HINT")
if python3 -I "$ROOT/scripts/harness.py" \
    --translations "$ROOT/translations/$NAME.psv" \
    --reference "$REFDIR" \
    --querymeta "$QMETA" \
    --paramdir "$NYSE/artifacts/parameters/$SIZE" \
    --date "$DATADATE" --out "$OUT" "${ARGS[@]}"; then
  date -u +%FT%TZ > "$OUT/harness.done"
else
  echo "exit $?" > "$OUT/harness.failed"
fi
