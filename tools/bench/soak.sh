#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Start / stop / inspect the unattended soak monitor for the self-test firmware (examples/bench-selftest.yaml).
#   SOAK_DIR=~/soak PORT=/dev/ttyUSB0 PYTHON=~/esphome-venv/bin/python  tools/bench/soak.sh start|stop|report|status
# start : detached serial logger (size-limited rotating logs) + detached RTL-SDR verifier (CSV line every INTERVAL s)
# report: soak_report.py summary   stop  : stops both cleanly (the logs and the CSV stay)   report : summary   status: are they running
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
dir="${SOAK_DIR:?set SOAK_DIR}"
port="${PORT:-/dev/ttyUSB0}"
py="${PYTHON:-python3}"
interval="${INTERVAL:-900}"
seconds="${SECONDS_PER_CHECK:-60}"
isrunning() { [ -f "$1" ] && kill -0 "$(cut -d' ' -f1 "$1")" 2>/dev/null; }
case "${1:-}" in
  start)
    mkdir -p "$dir/log" "$dir/tmp"
    free_kb=$(df -Pk "$dir" | awk 'NR==2{print $4}')
    [ "$free_kb" -gt 2000000 ] || { echo "less than 2 GB free, not starting"; exit 1; }
    if isrunning "$dir/logger.pid" || isrunning "$dir/verifier.pid"; then echo "already running"; exit 1; fi
    date +%s > "$dir/started"
    # logs: 5 x 5 MB raw (about 4 days at this log rate) + 3 x 2 MB events, the CSV is a few kB per day
    setsid nohup "$py" "$here/serial_log.py" --port "$port" --out "$dir/log/serial.log" --max-bytes 5000000 --backups 5 \
      --events "$dir/log/events.log" --events-max 2000000 >/dev/null 2>&1 </dev/null &
    echo $! > "$dir/logger.pid"
    setsid nohup "$py" "$here/soak_verify.py" --dir "$dir" --interval "$interval" --seconds "$seconds" >"$dir/verifier.out" 2>&1 </dev/null &
    echo $! > "$dir/verifier.pid"
    echo "started: logger $(cat "$dir/logger.pid"), verifier $(cat "$dir/verifier.pid")"
    ;;
  stop)
    for n in verifier logger; do
      pf="${dir:?}/${n:?}.pid"
      if isrunning "$pf"; then kill "$(cut -d' ' -f1 "$pf")" && echo "stopped $n"; else echo "$n was not running"; fi
      : > "$pf"
    done
    ;;
  report) exec "$py" "$here/soak_report.py" --dir "$dir" "${@:2}" ;;
  status)
    for n in logger verifier; do isrunning "$dir/$n.pid" && echo "$n running" || echo "$n NOT running"; done ;;
  *) echo "usage: SOAK_DIR=... $0 start|stop|report|status"; exit 2 ;;
esac
