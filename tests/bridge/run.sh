#!/usr/bin/env bash
# The tickerplant bridge end to end, without q: a day of history is loaded as
# usual; a stand-in tickerplant (fake_tp.py) publishes two days with an end of
# day between them; bridge.py must put exactly those rows in QuestDB, and
# report a gap when its state shows an unclean stop. Tables brt_trade, brt_quote.
# Usage: bash tests/bridge/run.sh COPY_ROOT [HOST]
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
S="$ROOT/plugin/scripts"
T="$ROOT/tests/bridge"
CR="$1"
HOST="${2:-localhost:9000}"
W="$CR/bridge_test"
UV="${UV:-uv}"
rm -rf "$W"
mkdir -p "$W"

"$UV" run -q --with numpy==2.5.5 --with pyarrow==26.0.1 python3 "$T/fake_tp.py" history "$W"
"$UV" run -q --with numpy==2.5.5 python3 "$T/fake_tp.py" expected "$W/expected.json"
printf '%s\n' '{"tables": {}}' \
  > "$W/overrides.json"
"$UV" run -q "$S/assess.py" --source "$W/export" --copy-root "$CR" --meta "$W/meta" \
  --overrides "$W/overrides.json" --live brt_trade,brt_quote --out "$W/mig"
# --live: tables this small would be PARTITION BY YEAR; fed by the bridge they must be DAY
python3 -I -c "import json,sys; t=json.load(open('$W/mig/manifest.json'))['tables']; sys.exit(0 if all(t[x]['partition_by']=='DAY' and t[x]['live'] for x in ('brt_trade','brt_quote')) else 'live tables must be PARTITION BY DAY')"
"$UV" run -q "$S/stage.py" --manifest "$W/mig/manifest.json" --force
python3 -I "$S/load.py" --manifest "$W/mig/manifest.json" --replace --host "$HOST"
"$UV" run -q "$S/verify_load.py" --manifest "$W/mig/manifest.json" --host "$HOST"

"$UV" run -q --with numpy==2.5.5 python3 "$T/fake_tp.py" serve "$W/port" &
FAKE=$!
trap 'kill $FAKE 2>/dev/null' EXIT
for _ in $(seq 1 100); do [ -s "$W/port" ] && break; sleep 0.1; done
"$UV" run -q "$S/bridge.py" --tp "127.0.0.1:$(cat "$W/port")" --manifest "$W/mig/manifest.json" \
  --state "$W/state.json" --host "$HOST" --max-seconds 5
"$UV" run -q "$T/check.py" "$W" "$HOST"

# refill a lost day from the HDB's copy, as after an outage of the bridge:
# drop the day in QuestDB, export it (here: the stand-in writes it), append it
for t in brt_trade brt_quote; do
  curl -sS -o /dev/null -G --data-urlencode "query=ALTER TABLE $t DROP PARTITION LIST '2026-07-02'" "http://$HOST/exec"
done
"$UV" run -q --with numpy==2.5.5 --with pyarrow==26.0.1 python3 "$T/fake_tp.py" refill "$W/refill"
"$UV" run -q "$S/assess.py" --source "$W/refill/export" --copy-root "$CR" --meta "$W/meta" \
  --overrides "$W/overrides.json" --live brt_trade,brt_quote --out "$W/refill/mig"
"$UV" run -q "$S/stage.py" --manifest "$W/refill/mig/manifest.json" --force
python3 -I "$S/load.py" --manifest "$W/refill/mig/manifest.json" --append --host "$HOST"
"$UV" run -q "$T/check.py" "$W" "$HOST"

# a restart later the same day leaves a gap: the next start must say so, from where QuestDB really stops
kill $FAKE
rm -f "$W/port"
"$UV" run -q --with numpy==2.5.5 python3 "$T/fake_tp.py" serve "$W/port" --quiet &
FAKE=$!
for _ in $(seq 1 100); do [ -s "$W/port" ] && break; sleep 0.1; done
python3 -I -c "import json; p='$W/state.json'; s=json.load(open(p)); s.update(clean_stop=False, date='2026-07-02'); json.dump(s, open(p, 'w'))"
OUT="$("$UV" run -q "$S/bridge.py" --tp "127.0.0.1:$(cat "$W/port")" --manifest "$W/mig/manifest.json" \
  --state "$W/state.json" --host "$HOST" --max-seconds 1)"
echo "$OUT"
echo "$OUT" | grep -q "^WARNING brt_trade: QuestDB has 2026-07-02 up to 2026-07-02T09:02:02.000002+00:00; rows published after that until this restart are missing" \
  || { echo "no gap warning from QuestDB's newest row"; exit 1; }
kill $FAKE

# a start with the day under way (batch 0 of 2026.07.02 went out before the bridge subscribed)
reset_live() {  # back to the loaded history: drop the live days
  for t in brt_trade brt_quote; do
    curl -sS -o /dev/null -G --data-urlencode "query=ALTER TABLE $t DROP PARTITION LIST '2026-07-02', '2026-07-03'" "http://$HOST/exec"
  done
}
midday() {  # start a stand-in that published batch 0 before anyone subscribed
  rm -f "$W/port"
  "$UV" run -q --with numpy==2.5.5 python3 "$T/fake_tp.py" serve "$W/port" --midday &
  FAKE=$!
  for _ in $(seq 1 100); do [ -s "$W/port" ] && break; sleep 0.1; done
}
# without a catch-up source: QuestDB lacks batch 0, and the bridge says from when it is complete
reset_live
midday
OUT="$("$UV" run -q "$S/bridge.py" --tp "127.0.0.1:$(cat "$W/port")" --manifest "$W/mig/manifest.json" \
  --state "$W/state_midday.json" --host "$HOST" --max-seconds 5)"
echo "$OUT"
kill $FAKE
echo "$OUT" | grep -q "^WARNING brt_trade: QuestDB is complete for 2026-07-02 from 2026-07-02T09:01:00+00:00 on" \
  || { echo "no 'complete from' warning"; exit 1; }
python3 -I -c "import json,sys; c=json.load(open('$W/state_midday.json'))['coverage']['2026-07-02']['brt_trade']; sys.exit(0 if c=={'complete_from': '2026-07-02T09:01:00+00:00', 'gaps': []} else c)"
# with --catch-up-from (here the stand-in keeps the day's rows, as an RDB): every row, once
reset_live
midday
"$UV" run -q "$S/bridge.py" --tp "127.0.0.1:$(cat "$W/port")" --manifest "$W/mig/manifest.json" \
  --catch-up-from "127.0.0.1:$(cat "$W/port")" --state "$W/state_catchup.json" --host "$HOST" --max-seconds 5
"$UV" run -q "$T/check.py" "$W" "$HOST" "$W/state_catchup.json"
python3 -I -c "import json,sys; c=json.load(open('$W/state_catchup.json'))['coverage']['2026-07-02']['brt_trade']; sys.exit(0 if c=={'complete_from': '2026-07-02T00:00:00+00:00', 'gaps': []} else c)"
echo "BRIDGE OK"
