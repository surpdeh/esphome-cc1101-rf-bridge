#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Run N consecutive SDR captures against a running serial log and check each one (txcheck.py).
#   WORK=~/work LOG=~/work/bench.log PYTHON=python3 tools/bench/bench_session.sh [captures=5] [seconds=480]
# Writes WORK/air-N.jsonl (decoded frames, deleted unless KEEP=1), WORK/tx-N.json (results) and prints each report.
set -uo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
work="${WORK:?set WORK}"; log="${LOG:?set LOG}"; py="${PYTHON:-python3}"
n="${1:-5}"; secs="${2:-480}"
mkdir -p "$work"
rc=0
for i in $(seq 1 "$n"); do
  echo "=== capture $i of $n ($secs s) $(date '+%F %T')"
  "$py" "$here/sdr_capture.py" --seconds "$secs" --out "$work/air-$i.jsonl" || { rc=1; continue; }
  "$py" "$here/txcheck.py" "$work/air-$i.jsonl" "$log" --json "$work/tx-$i.json" || rc=1
  [ -n "${KEEP:-}" ] || rm -f "${work:?}/air-$i.jsonl"
done
exit $rc
