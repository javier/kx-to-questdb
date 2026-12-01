#!/usr/bin/env bash
# Rerun KX's DuckDB pivot queries (24-29) with their parameters inlined, same
# settings as the "DuckDB (Index)" solution, writing outputs next to the
# phase 0 reference outputs. Writes $RUN/pivots.done or $RUN/pivots.failed.
#
# Usage: SIZE=tiny DATADATE=20260701 bash phase0-pivots.sh
set -uo pipefail

SIZE="${SIZE:-tiny}"
DATADATE="${DATADATE:-20260701}"
THREADS="${THREADS:-4}"
IDX="${IDX:-24,25,26,27,28,29}"
REPO=/data/work/NYSETAQBenchmarks
DATA=/data/taq
HERE="$(cd "$(dirname "$0")" && pwd)"
RUN="$DATA/$SIZE/reference/$DATADATE"
export PATH="$HOME/.local/bin:$PATH"

rm -f "$RUN/pivots.done" "$RUN/pivots.failed"
trap 'echo "exit $?" > "$RUN/pivots.failed"' ERR
set -e

cd "$REPO"
QF="$RUN/duckdb_inlined.psv"
python3 -I "$HERE/duckdb_inline_params.py" \
  ./artifacts/queries/inmemory/duckdb.psv "./artifacts/parameters/$SIZE" "$QF" "$IDX"

echo "== $(date -u +%FT%TZ) DuckDB pivots ($IDX)"
FLUSH=./flush/noflush.sh DUCKDB_THREADS="$THREADS" uv run pysrc/queryrunner/main.py \
  -date "$DATADATE" -storage_backend memory \
  -querymeta ./artifacts/queries/inmemory/querymeta.psv \
  -paramdir "./artifacts/parameters/$SIZE" \
  -db "$DATA/$SIZE/parquet/rowgroup" -engine duckdb_con \
  -sortcols time -indexon sym -queryfile "$QF" \
  -idx "$IDX" \
  -queryOutputDir "$RUN/output/DuckDB_Index_" \
  -result "$RUN/results/pivots.psv"

echo "== $(date -u +%FT%TZ) done"
date -u +%FT%TZ > "$RUN/pivots.done"
