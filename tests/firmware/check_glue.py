#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Feed the golden requests (valid and invalid) through the ArduinoJson mapping used by the ESPHome glue."""
import json
import pathlib
import subprocess
import sys

exe = sys.argv[1]
vec = pathlib.Path(__file__).resolve().parents[1] / "vectors"
cases = []  # (payload bytes, expected tx result, expected echo id or None, note)

inv = json.loads((vec / "invalid.json").read_text())
for c in inv["cases"]:
    if "raw" in c:
        payload = c["raw"].encode("utf-8", "surrogatepass") if isinstance(c["raw"], str) else bytes(c["raw"])
        req = None
    else:
        req = c["request"]
        payload = json.dumps(req).encode()
    rid = req.get("id") if isinstance(req, dict) else None
    cases.append((payload, c["expect_error"], rid if isinstance(rid, str) and 1 <= len(rid.encode()) <= 64 else None, c["id"]))

nvalid = 0
for name in ("lucci_uc7216t", "lucci_213280", "somfy_rts"):
    doc = json.loads((vec / f"{name}.json").read_text())
    for v in doc["vectors"]:
        req = {"id": "v-" + v["id"], "proto": v["protocol"], "params": v["params"]}
        cases.append((json.dumps(req).encode(), "ok", req["id"], v["id"]))
        nvalid += 1

stdin = "".join(p.hex() + "\n" for p, *_ in cases)
out = subprocess.run([exe], input=stdin, capture_output=True, text=True, check=True).stdout.splitlines()
assert len(out) == 2 * len(cases), (len(out), len(cases))
bad = 0
for i, (payload, want, want_id, note) in enumerate(cases):
    kind, res, idhex = out[2 * i].split("\t")
    got_id = bytes.fromhex(idhex).decode() if idhex else None
    if res != want or got_id != want_id:
        bad += 1
        if bad <= 20:
            print(f"FAIL {note}: got {res!r} id {got_id!r}, want {want!r} id {want_id!r}: {payload[:100]!r}")
    # config parser must never accept a tx request (it has no rx/freq/power) and must not crash on any payload
    kind, res, _ = out[2 * i + 1].split("\t")
    assert kind == "cfg" and res in ("bad_params",), (note, res)
if bad:
    sys.exit(f"{bad} mismatches")
print(f"check_glue: {len(cases)} payloads ({nvalid} valid, {len(inv['cases'])} invalid) map and validate as expected")
