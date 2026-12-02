#!/usr/bin/env bash
# Rebuild the q-semantics reference, then score a translation set three ways:
#   1. as loaded (posting index on sym)            -> /data/harness/generic-NAME
#   2. with /*+ no_index */ on every SELECT         -> /data/harness/generic-NAME-no_index
#   3. covering posting index (INCLUDE columns)     -> /data/harness/generic-NAME-covering
# then restore the plain posting index. Results must be identical in all
# three; timings are QuestDB vs QuestDB only.
# Marker: /data/harness/index-experiment.done|failed
set -uo pipefail
NAME="${1:-v1}"
ROOT=/data/work/kx-to-questdb
H=/data/harness
rm -f "$H/index-experiment.done" "$H/index-experiment.failed"
fail() { echo "$1" > "$H/index-experiment.failed"; exit 1; }
sql() {
  curl -sfG --data-urlencode "query=$1" http://localhost:9000/exec -o /dev/null || fail "sql: $1"
}

bash "$ROOT/scripts/phase0-qsem.sh" || fail "qsem rebuild"

bash "$ROOT/examples/taq/run-harness.sh" "$NAME" || fail "run plain"
HINT=no_index bash "$ROOT/examples/taq/run-harness.sh" "$NAME" || fail "run no_index"

sql "ALTER TABLE trade ALTER COLUMN sym DROP INDEX"
sql "ALTER TABLE quote ALTER COLUMN sym DROP INDEX"
sql "ALTER TABLE trade ALTER COLUMN sym ADD INDEX TYPE POSTING INCLUDE (price, size, ex, cond, stop)"
sql "ALTER TABLE quote ALTER COLUMN sym ADD INDEX TYPE POSTING INCLUDE (bid, ask, bsize, asize, ex, cond)"
REFTAG=-covering bash "$ROOT/examples/taq/run-harness.sh" "$NAME" || fail "run covering"

sql "ALTER TABLE trade ALTER COLUMN sym DROP INDEX"
sql "ALTER TABLE quote ALTER COLUMN sym DROP INDEX"
sql "ALTER TABLE trade ALTER COLUMN sym ADD INDEX TYPE POSTING"
sql "ALTER TABLE quote ALTER COLUMN sym ADD INDEX TYPE POSTING"
date -u +%FT%TZ > "$H/index-experiment.done"
