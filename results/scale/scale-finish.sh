#!/usr/bin/env bash
# Wait until sm_quote's WAL is applied (polling wal_tables, no long query),
# then verify_load. Markers /data/taq/small/finish.done or .failed.
set -uo pipefail
D=/data/taq/small
exec </dev/null >>"$D/finish.log" 2>&1
rm -f "$D/finish.done" "$D/finish.failed"
S=/data/work/kx-to-questdb/plugin/scripts
UV="$HOME/.local/bin/uv"
Q="SELECT writerTxn, sequencerTxn FROM wal_tables() WHERE name = 'sm_quote'"
while true; do
  r=$(curl -sS -G --data-urlencode "query=$Q" http://localhost:9000/exec | python3 -I -c "import json,sys; d=json.load(sys.stdin)['dataset'][0]; print(d[0], d[1])")
  echo "$(date -u +%FT%TZ) writerTxn sequencerTxn: $r"
  set -- $r
  [ "$1" = "$2" ] && break
  sleep 15
done
echo "== $(date -u +%FT%TZ) sm_quote WAL applied"
t0=$SECONDS
/usr/bin/time -v "$UV" run -q "$S/verify_load.py" --manifest "$D/mig/manifest.json" --json "$D/mig/verify.json" \
  2>"$D/time-verify.txt" || { cat "$D/time-verify.txt"; echo verify > "$D/finish.failed"; exit 1; }
printf 'verify\t%s\t%s\n' "$((SECONDS - t0))" "$(awk -F': ' '/Maximum resident/ {print $2}' "$D/time-verify.txt")" >> "$D/timings.tsv"
cat "$D/mig/verify.json"
curl -sS -G --data-urlencode "query=SELECT table_name, table_row_count FROM tables() WHERE table_name LIKE 'sm_%'" http://localhost:9000/exec
echo
curl -sS -G --data-urlencode "query=SELECT count(), count_distinct(sym), min(time), max(time) FROM sm_quote" http://localhost:9000/exec
echo
du -sh /data/questdb/db
date -u +%FT%TZ > "$D/finish.done"
