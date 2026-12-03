#!/usr/bin/env bash
# Rerun the small sm_quote load with the time-order staging (stage.py), to
# compare with the sym-major load of scale-run.sh. Same export, same
# overrides; assess now marks sm_quote for time order (sym-sorted, over 5M
# rows a date). Writes $D/timeorder.done or .failed, timings in $D/timeorder.tsv.
set -uo pipefail
D=/data/taq/small
ROOT=/data/work/kx-to-questdb
S="$ROOT/plugin/scripts"
UV="$HOME/.local/bin/uv"
rm -f "$D/timeorder.done" "$D/timeorder.failed" "$D/timeorder.tsv"
fail() { echo "failed at $1" > "$D/timeorder.failed"; exit 1; }
step() {  # name, command...
  local name="$1"; shift
  local t0=$SECONDS
  /usr/bin/time -v -o "$D/timeorder-$name.time" "$@" || fail "$name"
  printf '%s\t%s\t%s\n' "$name" "$((SECONDS - t0))" \
    "$(grep 'Maximum resident' "$D/timeorder-$name.time" | awk '{print $6}')" >> "$D/timeorder.tsv"
}
cd "$ROOT" || fail cd
step assess "$UV" run -q "$S/assess.py" --source "$D/src" --copy-root /data/taq \
  --overrides "$D/overrides.json" --stage-dir "$D/stage" --out "$D/mig-timeorder"
python3 -c "import json,sys; t=json.load(open('$D/mig-timeorder/manifest.json'))['tables']['sm_quote']; print('time_order', t['time_order']); sys.exit(0 if t['time_order'] else 1)" \
  || fail time_order_not_planned
step stage "$UV" run -q "$S/stage.py" --manifest "$D/mig-timeorder/manifest.json" --tables sm_quote --force
du -sh "$D/stage"
step load python3 -I "$S/load.py" --manifest "$D/mig-timeorder/manifest.json" --tables sm_quote --replace
step verify "$UV" run -q "$S/verify_load.py" --manifest "$D/mig-timeorder/manifest.json" --tables sm_quote \
  --json "$D/mig-timeorder/verify.json"
cat "$D/mig-timeorder/verify.json"
date -u +%FT%TZ > "$D/timeorder.done"
