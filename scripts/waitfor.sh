#!/usr/bin/env bash
# Block until any of the given marker files exists, or until TIMEOUT seconds.
# Prints which marker appeared; exits 0 on a marker, 124 on timeout.
# Run it on the host where the job runs, with literal paths:
#   ssh host "bash /data/work/waitfor.sh /path/job.done /path/job.failed"
set -uo pipefail
TIMEOUT="${TIMEOUT:-1800}"
[ "$#" -gt 0 ] || { echo "usage: waitfor.sh FILE [FILE...]"; exit 2; }
end=$((SECONDS + TIMEOUT))
while [ "$SECONDS" -lt "$end" ]; do
  for f in "$@"; do
    if [ -e "$f" ]; then echo "found $f"; cat "$f"; exit 0; fi
  done
  sleep 10
done
echo "timeout after $TIMEOUT s waiting for: $*"
exit 124
