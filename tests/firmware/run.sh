#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Build and run all host tests: normal build, then ASan+UBSan build. Build dirs live outside the source tree.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
root="${RF_BUILD_ROOT:-${TMPDIR:-/tmp}/rf_bridge_fw_build}"
for mode in plain sanitize; do
  opts=()
  [ "$mode" = sanitize ] && opts=(-DRF_SANITIZE=ON)
  echo "=== $mode build ($root/$mode)"
  cmake -S "$here" -B "$root/$mode" "${opts[@]}" >/dev/null
  cmake --build "$root/$mode" -j"$(nproc)"
  ctest --test-dir "$root/$mode" --output-on-failure
done
# the library must also build as C++11 and C++14
for std in 11 14; do
  echo "=== C++$std build"
  cmake -S "$here" -B "$root/std$std" -DRF_CXX_STD=$std >/dev/null
  cmake --build "$root/std$std" -j"$(nproc)" >/dev/null
  "$root/std$std/protocol_tests" | tail -1
  "$root/std$std/core_tests" | tail -1
done
