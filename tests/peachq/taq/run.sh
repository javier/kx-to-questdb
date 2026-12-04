#!/usr/bin/env bash
# One-off check of the TAQ translations against q run by PeachQ (not in CI).
#
# Downloads NYSE TAQ 2026-07-01 for the `tiny` size (Z symbols): the Z quote
# file (154 MB) and the reference master as published, and the whole-market
# trade file (4.45 GB) streamed and filtered to Z rows on the fly, with a
# 1 GB cap on what is written. Quotes are cut to three time windows that
# cover every time filter in the queries; trades are kept whole.
# The same data goes into PeachQ (serve.q, with KX's column types) and,
# through KX's Parquet converter functions and the plugin's pipeline, into
# QuestDB. KX's 84 q queries and our 21 held-out q queries run on PeachQ
# (capture.py reference); translations/v1.psv and heldout-skill.psv run on
# QuestDB (harness.py) and are compared row by row.
#
# Usage: bash tests/peachq/taq/run.sh WORK Q HOST COPY_ROOT
#   WORK       working folder (about 700 MB)
#   Q          the PeachQ binary
#   HOST       QuestDB host:port, whose sql.copy.root is COPY_ROOT
#   COPY_ROOT  host folder mounted as QuestDB's copy root
set -euo pipefail
WORK="$1"
Q="$2"
HOST="$3"
CR="$4"
ROOT="$(cd "$(dirname "$0")/../../.." && pwd)"
HERE="$ROOT/tests/peachq/taq"
S="$ROOT/plugin/scripts"
BENCH="$ROOT/vendor/NYSETAQBenchmarks"
PARAMS="$BENCH/artifacts/parameters/tiny"
DATE=20260701
PORT="${PORT:-15090}"

python3 -I "$HERE/fetch.py" "$WORK/raw" "$DATE" 1024
python3 -I "$HERE/cut.py" "$WORK/raw" "$WORK/cut" "$DATE"
python3 -I "$HERE/make_queries.py" "$BENCH/artifacts/queries/inmemory/kdb.psv" "$WORK/queries.jsonl"
python3 -I "$HERE/make_queries.py" "$ROOT/heldout/kdb.psv" "$WORK/heldout_queries.jsonl"

# q side
"$Q" "$HERE/serve.q" "$WORK/cut" "$DATE" "$PARAMS" "$BENCH/src" -p "$PORT" &
QPID=$!
trap 'kill "$QPID" 2>/dev/null || true' EXIT
uv run -q "$ROOT/tests/peachq/check.py" wait "localhost:$PORT" 600
rm -rf "$WORK/ref" "$WORK/ref_heldout"
uv run -q "$S/capture.py" reference --kdb "localhost:$PORT" --queries "$WORK/queries.jsonl" --out "$WORK/ref"
uv run -q "$S/capture.py" reference --kdb "localhost:$PORT" --queries "$WORK/heldout_queries.jsonl" --out "$WORK/ref_heldout"
kill "$QPID"

# QuestDB side
rm -rf "$CR/rowgroup" "$CR/kdbmig_stage" "$WORK/mig"
uv run -q --no-project --with pyarrow==26.0.1 --with toolz==1.0.0 python3 \
  "$ROOT/examples/taq/stream_convert.py" "$BENCH/pysrc/taqToParquet" "$WORK/cut" "$CR/rowgroup" "$DATE" Z-Z
uv run -q "$S/assess.py" --source "$CR/rowgroup" --copy-root "$CR" \
  --overrides "$ROOT/examples/taq/overrides.json" --out "$WORK/mig"
uv run -q "$S/stage.py" --manifest "$WORK/mig/manifest.json" --force
python3 -I "$S/load.py" --manifest "$WORK/mig/manifest.json" --replace --host "$HOST"
uv run -q "$S/verify_load.py" --manifest "$WORK/mig/manifest.json" --host "$HOST"
python3 -I "$ROOT/examples/taq/load_timebuckets.py" "$PARAMS/timeBuckets.txt" 2026-07-01 --host "$HOST"
python3 -I "$ROOT/examples/taq/make_params.py" "$PARAMS" 2026-07-01 "$WORK/params.json"

# 62 sums a real column: q accumulates in single precision
uv run -q "$S/harness.py" --queries "$BENCH/artifacts/queries/inmemory/querymeta.psv" \
  --translations "$ROOT/translations/v1.psv" --reference "$WORK/ref" \
  --params "$WORK/params.json" --out "$WORK/runs/v1" --host "$HOST" --float-rel 62=1e-4
uv run -q "$S/harness.py" --queries "$ROOT/heldout/querymeta.psv" \
  --translations "$ROOT/translations/heldout-skill.psv" --reference "$WORK/ref_heldout" \
  --params "$WORK/params.json" --out "$WORK/runs/heldout" --host "$HOST"
# the harness records failures in summary.json rather than in its exit code
python3 -I -c '
import json, sys
bad = [p for p in sys.argv[1:] if (s := json.load(open(p))).get("PASS") != s["total"]]
sys.exit(f"not all PASS: {bad}" if bad else 0)' "$WORK/runs/v1/summary.json" "$WORK/runs/heldout/summary.json"
echo "TAQ ON PEACHQ OK"
