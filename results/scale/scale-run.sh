#!/usr/bin/env bash
# Scale check on the playground: TAQ SIZE=small through the generic pipeline
# into sm_* tables. Each step is timed into $D/timings.tsv; markers
# $D/run.done or $D/run.failed. Log in $D/run.log.
set -uo pipefail
SIZE=small
DATADATE=20260701
D=/data/taq/$SIZE
mkdir -p "$D"
exec </dev/null >>"$D/run.log" 2>&1
rm -f "$D/run.done" "$D/run.failed"
ROOT=/data/work/kx-to-questdb
S="$ROOT/plugin/scripts"
BENCH=/data/work/NYSETAQBenchmarks
UV="$HOME/.local/bin/uv"
export PATH="$HOME/.local/bin:$PATH"
fail() { echo "failed at $1" > "$D/run.failed"; exit 1; }
step() {
  local name="$1"; shift
  echo "== $(date -u +%FT%TZ) start $name"
  local t0=$SECONDS
  /usr/bin/time -v "$@" 2>"$D/time-$name.txt" || { cat "$D/time-$name.txt"; fail "$name"; }
  local el=$((SECONDS - t0))
  local rss
  rss=$(awk -F': ' '/Maximum resident/ {print $2}' "$D/time-$name.txt")
  printf '%s\t%s\t%s\n' "$name" "$el" "$rss" >> "$D/timings.tsv"
  echo "== $(date -u +%FT%TZ) end $name ${el}s maxrss_kb=$rss"
}
df -h /data
free -g

cd "$BENCH" || fail cd
step download ./external/kx/taq/scripts/getPSVs.sh --csvdir "$D/psv" --dates "$DATADATE" --size "$SIZE"
ls -la "$D/psv"
# KX's converter reads a whole quote PSV into memory (BBO_X is 7.9 GB and is
# killed on 16 GB): stream it with the same converter functions instead
rm -rf "$D/parquet/rowgroup"
step convert "$UV" run -q --no-project --with pyarrow==26.0.1 --with toolz==1.0.0 python3 \
  /data/work/stream_convert.py "$BENCH/pysrc/taqToParquet" "$D/psv" "$D/parquet/rowgroup" "$DATADATE" X-Z
du -sh "$D/psv" "$D/parquet/rowgroup"

# separately named tables: hard-linked copies of the Parquet tree
rm -rf "$D/src"
mkdir -p "$D/src"
cp -al "$D/parquet/rowgroup/trade" "$D/src/sm_trade"
cp -al "$D/parquet/rowgroup/quote" "$D/src/sm_quote"
cp -al "$D/parquet/rowgroup/master" "$D/src/sm_master"
ln "$D/parquet/rowgroup/exnames.parquet" "$D/src/sm_exnames.parquet"
cat > "$D/overrides.json" <<'EOF'
{"tables": {
  "sm_trade": {"partition_by": "DAY", "columns": {"sym": {"index": "posting"}}},
  "sm_quote": {"partition_by": "DAY", "columns": {"sym": {"index": "posting"}}}
}}
EOF

cd "$ROOT" || fail cd2
step assess "$UV" run -q "$S/assess.py" --source "$D/src" --copy-root /data/taq \
  --overrides "$D/overrides.json" --stage-dir "$D/stage" --out "$D/mig"
step stage "$UV" run -q "$S/stage.py" --manifest "$D/mig/manifest.json" --force
du -sh "$D/stage"
step load python3 -I "$S/load.py" --manifest "$D/mig/manifest.json" --replace
step verify "$UV" run -q "$S/verify_load.py" --manifest "$D/mig/manifest.json" --json "$D/mig/verify.json"
cat "$D/mig/verify.json"
curl -sS -G --data-urlencode "query=SELECT table_name, table_row_count, table_disk_size FROM tables() WHERE table_name LIKE 'sm_%'" http://localhost:9000/exec
echo
df -h /data
date -u +%FT%TZ > "$D/run.done"
