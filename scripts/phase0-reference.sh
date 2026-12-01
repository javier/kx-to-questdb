#!/usr/bin/env bash
# Phase 0 on the playground: download NYSE TAQ sample, convert to Parquet with
# KX's Python converter, and run KX's DuckDB query set saving every query
# output as the reference results. No kdb involved.
#
# Usage: SIZE=tiny DATADATE=20260701 bash phase0-reference.sh
set -euo pipefail

SIZE="${SIZE:-tiny}"
DATADATE="${DATADATE:-20260701}"
THREADS="${THREADS:-4}"
REPO=/data/work/NYSETAQBenchmarks
DATA=/data/taq
export PATH="$HOME/.local/bin:$PATH"

cd "$REPO"

echo "== $(date -u +%FT%TZ) download PSVs ($SIZE, $DATADATE)"
./external/kx/taq/scripts/getPSVs.sh --csvdir "$DATA/$SIZE/psv" --dates "$DATADATE" --size "$SIZE"

echo "== $(date -u +%FT%TZ) convert to Parquet"
if [ ! -d "$DATA/$SIZE/parquet/rowgroup/quote" ]; then
  SIZE="$SIZE" SYMBOLSTOREDAS=ROWGROUP DATAFORMAT=parquet \
    ./generateDB.sh "$DATA/$SIZE/psv" "$DATA/$SIZE/parquet/rowgroup" "$DATADATE"
fi

echo "== $(date -u +%FT%TZ) DuckDB reference run"
RUN="$DATA/$SIZE/reference/$DATADATE"
mkdir -p "$RUN"
./benchmarks/inmemory/queryEngines.sh \
  --db-dir "$DATA/$SIZE" \
  --param-dir "./artifacts/parameters/$SIZE" \
  --datadate "$DATADATE" \
  --threads "$THREADS" \
  --engines duckdb \
  --solutions "DuckDB (Index)" \
  --result-dir "$RUN/results" \
  --query-output-dir "$RUN/output"

echo "== $(date -u +%FT%TZ) done"
ls "$RUN/output"
