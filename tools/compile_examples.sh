#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Compile (or only validate, with CMD=config) every example and the documented variants with placeholder secrets.
# Works on a COPY of the repo (variants are generated next to the examples), so the source tree stays clean.
#   ESPHOME=~/esphome-venv/bin/esphome tools/compile_examples.sh [workdir]      # default workdir: ./.compile-work
#   CMD=config tools/compile_examples.sh                                         # validation only
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
work="${1:-$here/.compile-work}"
esphome="${ESPHOME:-esphome}"
cmd="${CMD:-compile}"
rm -rf "$work/repo"; mkdir -p "$work/repo"
cp -r "$here/components" "$here/examples" "$work/repo/"
cd "$work/repo/examples"
cp secrets.example.yaml secrets.yaml
sed 's#packages/runtime_mqtt.yaml#packages/secrets_mqtt.yaml#' esp8266-d1-mini.yaml > variant-d1-secrets-mqtt.yaml
sed 's#packages/security_secrets.yaml#packages/security_open.yaml#' esp8266-d1-mini.yaml > variant-d1-open.yaml
sed 's#^  version: 2#  version: 3#' esp8266-d1-mini.yaml > variant-d1-web3.yaml
sed -e 's#^  filter_bandwidth: 203kHz.*#  filter_bandwidth: 325kHz#' -e 's#^    rx: 433.98MHz.*#    rx: 433.90MHz\n  rx_min_interval: 2s#' esp8266-d1-mini.yaml > variant-d1-gate-rx.yaml
fail=0
for f in esp8266-d1-mini esp32-devkit variant-d1-secrets-mqtt variant-d1-open variant-d1-web3 variant-d1-gate-rx; do
  [ -n "${ONLY:-}" ] && [[ " $ONLY " != *" $f "* ]] && continue
  echo "=== $cmd $f"
  if "$esphome" "$cmd" "$f.yaml" > "$work/$f.log" 2>&1; then
    echo "OK"; grep -E "^(RAM|Flash):" "$work/$f.log" || true
  else
    echo "FAILED (see $work/$f.log)"; tail -15 "$work/$f.log"; fail=1
  fi
done
exit $fail
