#!/usr/bin/env bash
# Generate reference outputs for the held-out q queries (heldout/kdb.psv)
# from heldout/duckdb_ref.psv, written to q semantics, using KX's DuckDB
# runner with the "DuckDB (Index)" settings. Marker: $OUT/heldout.done|failed
set -uo pipefail
SIZE="${SIZE:-tiny}"
DATADATE="${DATADATE:-20260701}"
REPO=/data/work/NYSETAQBenchmarks
ROOT=/data/work/kx-to-questdb
OUT="/data/taq/$SIZE/reference/$DATADATE/heldout"
export PATH="$HOME/.local/bin:$PATH"
mkdir -p "$OUT/output"
rm -f "$OUT/heldout.done" "$OUT/heldout.failed"
trap 'echo "exit $?" > "$OUT/heldout.failed"' ERR
set -e
cd "$REPO"
FLUSH=./flush/noflush.sh DUCKDB_THREADS=4 uv run pysrc/queryrunner/main.py \
  -date "$DATADATE" -storage_backend memory \
  -querymeta "$ROOT/heldout/querymeta.psv" \
  -paramdir "./artifacts/parameters/$SIZE" \
  -db "/data/taq/$SIZE/parquet/rowgroup" -engine duckdb_con \
  -sortcols time -indexon sym -queryfile "$ROOT/heldout/duckdb_ref.psv" \
  -queryOutputDir "$OUT/output" -result "$OUT/results.psv"
date -u +%FT%TZ > "$OUT/heldout.done"
