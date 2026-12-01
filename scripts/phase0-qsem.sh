#!/usr/bin/env bash
# Build the q-semantics reference: rerun the DuckDB queries corrected by
# duckdb_qsemantics.py (same "DuckDB (Index)" settings), then assemble
# output/DuckDB_qsem = corrected outputs + unchanged originals (symlinks).
# Writes $RUN/qsem.done or $RUN/qsem.failed (watch with waitfor.sh).
set -uo pipefail
SIZE="${SIZE:-tiny}"
DATADATE="${DATADATE:-20260701}"
THREADS="${THREADS:-4}"
IDX="18,19,20,21,22,23,24,25,26,27,28,29,49,50,54,61"
PIVOTS="24,25,26,27,28,29"
REPO=/data/work/NYSETAQBenchmarks
HERE="$(cd "$(dirname "$0")" && pwd)"
RUN="/data/taq/$SIZE/reference/$DATADATE"
ORIG="$RUN/output/DuckDB_Index_"
NEW="$RUN/output/qsem_changed"
DEST="$RUN/output/DuckDB_qsem"
export PATH="$HOME/.local/bin:$PATH"

rm -f "$RUN/qsem.done" "$RUN/qsem.failed"
trap 'echo "exit $?" > "$RUN/qsem.failed"' ERR
set -e
cd "$REPO"
python3 -I "$HERE/duckdb_qsemantics.py" ./artifacts/queries/inmemory/duckdb.psv "$RUN/duckdb_qsem.psv"
python3 -I "$HERE/duckdb_inline_params.py" "$RUN/duckdb_qsem.psv" "./artifacts/parameters/$SIZE" \
  "$RUN/duckdb_qsem_inlined.psv" "$PIVOTS"
rm -rf "$NEW"
mkdir -p "$NEW"
echo "== $(date -u +%FT%TZ) DuckDB q-semantics run ($IDX)"
FLUSH=./flush/noflush.sh DUCKDB_THREADS="$THREADS" uv run pysrc/queryrunner/main.py \
  -date "$DATADATE" -storage_backend memory \
  -querymeta ./artifacts/queries/inmemory/querymeta.psv \
  -paramdir "./artifacts/parameters/$SIZE" \
  -db "/data/taq/$SIZE/parquet/rowgroup" -engine duckdb_con \
  -sortcols time -indexon sym -queryfile "$RUN/duckdb_qsem_inlined.psv" \
  -idx "$IDX" -queryOutputDir "$NEW" -result "$RUN/results/qsem.psv"
rm -rf "$DEST"
mkdir -p "$DEST"
for f in "$ORIG"/queryoutput_*.csv; do
  ln -s "$f" "$DEST/$(basename "$f")"
done
for f in "$NEW"/queryoutput_*.csv; do
  rm -f "$DEST/$(basename "$f")"
  cp "$f" "$DEST/"
done
echo "== $(date -u +%FT%TZ) done: $(ls "$NEW" | wc -l) corrected outputs"
date -u +%FT%TZ > "$RUN/qsem.done"
