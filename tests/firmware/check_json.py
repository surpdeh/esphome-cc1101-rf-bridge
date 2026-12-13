#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Run `core_tests --emit` and check that every JSON line it prints parses and echoes its id exactly."""
import json
import subprocess
import sys

exe = sys.argv[1]
proc = subprocess.run([exe, "--emit"], capture_output=True, check=False)
sys.stderr.write(proc.stderr.decode(errors="replace"))
if proc.returncode != 0:
    sys.exit("core_tests --emit failed")
lines = proc.stdout.decode("utf-8").splitlines()
kinds = {}
for ln in lines:
    kind, idhex, text = ln.split("\t", 2)
    obj = json.loads(text)  # must be valid JSON
    assert isinstance(obj, dict), ln
    kinds[kind] = kinds.get(kind, 0) + 1
    if idhex:
        want = bytes.fromhex(idhex).decode("utf-8")
        assert obj.get("id") == want, f"id mismatch: {obj.get('id')!r} != {want!r}"
    if kind.startswith("tx_ok"):
        assert obj["ok"] is True and isinstance(obj["frames"], int) and isinstance(obj["ms"], int)
    if kind.startswith("tx_err"):
        assert obj["ok"] is False and obj["error"] in (
            "bad_params", "unknown_protocol", "unknown_button", "out_of_range", "busy", "too_large", "unsupported")
    if kind == "rx":
        assert obj["proto"] in ("lucci_uc7216t", "lucci_213280", "somfy_rts", "gate_opening") and isinstance(obj["ts_ms"], int)
        assert isinstance(obj["params"], dict) and obj["params"]
    if kind == "info":
        assert isinstance(obj["version"], str) and len(obj["protocols"]) == 3
assert len(lines) >= 25, f"too few JSON lines: {len(lines)}"
print(f"check_json: {len(lines)} JSON documents valid {dict(sorted(kinds.items()))}")
