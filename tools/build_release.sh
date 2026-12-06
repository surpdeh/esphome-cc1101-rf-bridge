#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Build the secret-free release firmware for each target and collect it in an output directory:
#   <target>.factory.bin   full image, flash at offset 0 (ESP Web Tools / esptool)
#   <target>.ota.bin       image for over-the-air updates
#   SHA256SUMS
# Uses packages/security_open.yaml (no secrets in the binary) and the runtime MQTT package. Works on a copy of the repo.
#   ESPHOME=esphome tools/build_release.sh <outdir> [target...]      # targets: esp8266-d1-mini esp32-devkit
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
out="$(mkdir -p "${1:?usage: build_release.sh <outdir> [target...]}" && cd "$1" && pwd)"; shift
targets=("$@"); [ ${#targets[@]} -eq 0 ] && targets=(esp8266-d1-mini esp32-devkit)
esphome="${ESPHOME:-esphome}"
work="$(mktemp -d)"; trap 'rm -rf "$work"' EXIT
cp -r "$here/components" "$here/examples" "$work/"
cd "$work/examples"
cp secrets.example.yaml secrets.yaml      # only needed so !secret references resolve; open profile uses none
for t in "${targets[@]}"; do
  sed 's#packages/security_secrets.yaml#packages/security_open.yaml#' "$t.yaml" > "release-$t.yaml"
  "$esphome" compile "release-$t.yaml"
  # ESP8266 (PlatformIO) keeps images in .pioenvs/<name>/, ESP32 (ESP-IDF) in build/; find them rather than assume.
  b=".esphome/build/rfbridge"
  fac="$(find "$b" -name firmware.factory.bin | head -n1)"
  ota="$(find "$b" -name firmware.ota.bin | head -n1)"
  [ -n "$ota" ] || ota="$(find "$b" \( -name firmware.bin -o -name rfbridge.bin \) -path '*build*' ! -path '*bootloader*' | head -n1)"
  [ -n "$fac" ] || fac="$ota"
  [ -n "$fac" ] && [ -n "$ota" ] || { echo "no firmware images found under $b" >&2; find "$b" -name '*.bin' >&2; exit 1; }
  cp "$fac" "$out/$t.factory.bin"; cp "$ota" "$out/$t.ota.bin"
  rm -rf .esphome
done
cd "$out" && sha256sum ./*.bin | sed 's# \./# #' > SHA256SUMS
cat SHA256SUMS
