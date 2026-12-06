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
  b=".esphome/build/rfbridge/.pioenvs/rfbridge"
  fac="$b/firmware.factory.bin"; ota="$b/firmware.ota.bin"
  [ -f "$fac" ] || fac="$b/firmware.bin"
  [ -f "$ota" ] || ota="$b/firmware.bin"
  cp "$fac" "$out/$t.factory.bin"; cp "$ota" "$out/$t.ota.bin"
  rm -rf .esphome
done
cd "$out" && sha256sum ./*.bin | sed 's# \./# #' > SHA256SUMS
cat SHA256SUMS
