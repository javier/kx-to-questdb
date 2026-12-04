#!/usr/bin/env bash
# A small kdb+ estate to try the plugin on without kdb+: the q processes of
# the PeachQ suite, left running.
#   bash tests/peachq/estate.sh start DIR [Q]   generate the HDB in DIR, start
#                                              the HDB (port 5012, logins from
#                                              users.txt) and a tickerplant
#                                              (port 5010)
#   bash tests/peachq/estate.sh stop DIR       stop both
# Q is PeachQ's q (github.com/peachq-org/peachq), default $PEACHQ, else q on
# the PATH. Logins: admin, alice and bob, passwords in users.txt (test only).
set -euo pipefail
T="$(cd "$(dirname "$0")" && pwd)"
ACTION="$1"
D="$2"
Q="${3:-${PEACHQ:-q}}"
case "$ACTION" in
  start)
    mkdir -p "$D"
    D="$(cd "$D" && pwd)"
    [ -d "$D/hdb" ] || "$Q" "$T/gen.q" "$D/hdb"
    nohup "$Q" "$T/hdb.q" "$D/hdb" -p 5012 -U "$T/users.txt" < /dev/null > "$D/hdb.log" 2>&1 &
    echo $! > "$D/hdb.pid"
    nohup "$Q" "$T/tp.q" -p 5010 < /dev/null > "$D/tp.log" 2>&1 &
    echo $! > "$D/tp.pid"
    uv run -q "$T/check.py" wait localhost:5012
    uv run -q "$T/check.py" wait localhost:5010
    echo "HDB         localhost:5012  (pq_trade, pq_quote, pq_instr, pq_accounts, pq_ent; .api.* and .risk.* functions)"
    echo "tickerplant localhost:5010  (pq_trade, pq_quote; keeps the day's rows, so it is also the RDB)"
    echo "logins      admin / alice / bob, passwords in $T/users.txt"
    echo "stop with   bash $T/estate.sh stop $D"
    ;;
  stop)
    for p in hdb tp; do
      f="$D/$p.pid"
      [ -f "$f" ] && kill "$(cat "$f")" 2> /dev/null && echo "stopped $p"
      rm -f "$f"
    done
    ;;
  *)
    sed -n '2,12p' "$0"
    exit 1
    ;;
esac
