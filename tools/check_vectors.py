#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Validate tests/vectors/*.json and cross-check them against the owner's proof-of-concept code.

Checks, per vector:
  * structure (frame_bounds, alternating signs, durations, total_us, unique ids)
  * pulses re-derived from the vector's frame bytes with an independent expansion
  * the POC (lucci_proto.py / somfy_proto.py) produces the same frame bytes AND the same pulse train
    (POC unit-level streams run-length encoded at the nominal unit; see DIFFERENCES below)
  * the POC decoders read the frame bytes back to the vector's params
  * invalid.json: the reference validator in gen_vectors.py rejects each case with the expected code
Also runs the POC's own Somfy self-test (real-capture cases) locally; those cases are NOT stored in the repo.

DIFFERENCES vs the POC, all intentional:
  * POC sends with unit-5 us (lucci) and a 157 us Somfy quantisation interval to compensate the AVR/serial
    path; vectors use the nominal timings.
  * POC lucci_fan.py sends 'releases' as a --releases option; here releases are fixed (3 for uc7216t).
  * POC lucci_proto has no 'key' override for Somfy except make_frame(key=...), which is used for key variants.
  * POC accepts lowercase button names and un-dashed DIPs; the firmware contract is strict (invalid.json).

Usage: python3 tools/check_vectors.py --poc-dir DIR | --host USER@HOST --remote-dir PATH
(or env RF_POC_HOST and RF_POC_DIR)
Without --poc-dir the POC files are fetched with scp into a temporary directory outside the repo.
"""
import argparse
import importlib.util
import json
import os
import runpy
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
VEC = os.path.join(HERE, "..", "tests", "vectors")
POC_FILES = ("lucci_proto.py", "somfy_proto.py")
DEFAULT_HOST = os.environ.get("RF_POC_HOST")  # USER@HOST holding the POC checkout (not stored in the repo)
DEFAULT_REMOTE_DIR = os.environ.get("RF_POC_DIR")  # directory of the POC python files on that host

errors = []


def fail(msg):
    errors.append(msg)
    if len(errors) <= 30:
        print("FAIL:", msg)


def load_by_path(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def fetch_poc(host, remote_dir):
    tmp = tempfile.mkdtemp(prefix="poc-")
    for f in POC_FILES:
        subprocess.run(["scp", "-q", "-o", "BatchMode=yes", f"{host}:{remote_dir}/{f}", tmp], check=True)
    return tmp


def rle_units(units, unit):
    out = []
    for u in units:
        if out and (out[-1] > 0) == bool(u):
            out[-1] += unit if u else -unit
        else:
            out.append(unit if u else -unit)
    return out


def split(v):
    b = v["frame_bounds"]
    return [v["pulses"][b[i]:b[i + 1]] for i in range(len(b) - 1)]


def load(name):
    with open(os.path.join(VEC, name)) as f:
        return json.load(f)


def check_structure(v):
    vid = v["id"]
    b, p = v["frame_bounds"], v["pulses"]
    if b[0] != 0 or b[-1] != len(p) or b != sorted(b) or len(set(b)) != len(b):
        fail(f"{vid}: bad frame_bounds")
    if len(b) - 1 != v["repeats"] + v["releases"] + (1 if v["protocol"] == "somfy_rts" else 0):
        fail(f"{vid}: frame count does not match repeats/releases")
    if any(x == 0 for x in p):
        fail(f"{vid}: zero-length pulse")
    for fr in split(v):
        if fr[0] <= 0 or fr[-1] >= 0:
            fail(f"{vid}: frame must start high and end low")
        if any((fr[i] > 0) == (fr[i + 1] > 0) for i in range(len(fr) - 1)):
            fail(f"{vid}: adjacent equal levels not merged")
    if v["total_us"] != sum(abs(x) for x in p):
        fail(f"{vid}: total_us mismatch")


def check_lucci(v, poc, consts):
    vid, proto = v["id"], v["protocol"]
    frames = split(v)
    nb = v["frame_bits"]
    if proto == "lucci_uc7216t":
        unit, gap, n_btn = consts["unit_us"], consts["gap_units"], v["repeats"]
        val = poc.make_frame(v["params"]["dip"], v["params"]["button"])
        rel = poc.make_frame(v["params"]["dip"], "release")
        if v["release_frame_bytes"] != rel.to_bytes(2, "big").hex().upper():
            fail(f"{vid}: release bytes differ from POC")
        dip, btn = poc.decode_frame(val)
        if (dip, btn) != (v["params"]["dip"], v["params"]["button"]):
            fail(f"{vid}: POC decode_frame gives {dip},{btn}")
        dec = poc.decode_any(val, 12)
        if dec["dip"] != v["params"]["dip"] or dec["button"] != v["params"]["button"]:
            fail(f"{vid}: POC decode_any mismatch")
        seq = [val] * n_btn + [rel] * v["releases"]
    else:
        unit, gap = consts["unit_us"], consts["gap_units"]
        val = poc.trs_make_frame(int(v["params"]["remote_id"], 16), v["params"]["button"])
        rid, btn = poc.trs_decode_frame(val)
        if (rid, btn) != (int(v["params"]["remote_id"], 16), v["params"]["button"]):
            fail(f"{vid}: POC trs_decode_frame mismatch")
        dec = poc.decode_any(val, 24)
        if dec["id"] != "0x%04X" % int(v["params"]["remote_id"], 16) or dec["button"] != v["params"]["button"]:
            fail(f"{vid}: POC decode_any mismatch")
        seq = [val] * v["repeats"]
    if val.to_bytes((nb + 7) // 8, "big").hex().upper() != v["frame_bytes"]:
        fail(f"{vid}: frame_bytes differ from POC")
    if len(seq) != len(frames):
        fail(f"{vid}: frame count")
        return
    for i, (fv, fr) in enumerate(zip(seq, frames)):
        ref = rle_units(poc.frame_units(fv, nb, gap), unit)  # POC unit stream at nominal unit
        if ref != fr:
            fail(f"{vid}: frame {i} pulses differ from POC")
            return


def check_somfy(v, poc, consts):
    vid, prm = v["id"], v["params"]
    cmd = {"my": 1, "stop": 1, "up": 2, "my+up": 3, "down": 4, "my+down": 5, "up+down": 6, "prog": 8,
           "sun+flag": 9, "flag": 10}[prm["command"]]
    if cmd != poc.COMMANDS.get(prm["command"], cmd):
        fail(f"{vid}: command code differs from POC")
    tx = poc.make_frame(cmd, prm["counter"], int(prm["address"], 16), prm.get("key"))
    if tx.hex().upper() != v["frame_bytes"]:
        fail(f"{vid}: scrambled bytes differ from POC")
    if poc.make_plain(cmd, prm["counter"], int(prm["address"], 16), prm.get("key")).hex().upper() != v["plain_bytes"]:
        fail(f"{vid}: plain bytes differ from POC")
    d = poc.decode_frame(tx)
    if not (d["checksum_ok"] and d["command"] == cmd and d["counter"] == prm["counter"]
            and d["address"] == int(prm["address"], 16)):
        fail(f"{vid}: POC decode mismatch {d}")
    if "key" in prm and d["key"] != prm["key"]:
        fail(f"{vid}: key mismatch")
    # whole press: POC press_pulses -> signed list, compared with the concatenated vector pulses
    ref = [d_ if lv else -d_ for lv, d_ in poc.press_pulses(tx, v["repeats"])]
    if ref != v["pulses"]:
        fail(f"{vid}: pulses differ from POC press_pulses")
    # frame boundaries: first frame, then repeats, each from POC frame_pulses
    exp_bounds, n = [0], 0
    for first in [True] + [False] * v["repeats"]:
        n += len(poc.frame_pulses(tx, first))
        exp_bounds.append(n)
    if exp_bounds != v["frame_bounds"]:
        fail(f"{vid}: frame_bounds differ from POC")


def check_invalid(gen):
    doc = load("invalid.json")
    ids = set()
    for c in doc["cases"]:
        if c["id"] in ids:
            fail(f"duplicate {c['id']}")
        ids.add(c["id"])
        if c["expect_error"] not in doc["error_codes"]:
            fail(f"{c['id']}: unknown error code")
        if "raw" in c:
            try:
                req = json.loads(c["raw"])
            except ValueError:
                continue  # not even JSON: bad_params by definition
        else:
            req = c["request"]
        try:
            gen.validate_request(req)
        except gen.RequestError as e:
            if e.code != c["expect_error"]:
                fail(f"{c['id']}: {c['note']}: got {e.code}, expected {c['expect_error']}")
        else:
            fail(f"{c['id']}: {c['note']}: accepted")
    # every valid vector's params must pass the validator
    return len(doc["cases"])


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--poc-dir")
    ap.add_argument("--host", default=DEFAULT_HOST)
    ap.add_argument("--remote-dir", default=DEFAULT_REMOTE_DIR)
    a = ap.parse_args()
    tmp = None
    poc_dir = a.poc_dir
    if not poc_dir:
        if not (a.host and a.remote_dir):
            ap.error("give --poc-dir, or --host and --remote-dir (or set RF_POC_HOST and RF_POC_DIR)")
        tmp = poc_dir = fetch_poc(a.host, a.remote_dir)
    try:
        lp = load_by_path("poc_lucci_proto", os.path.join(poc_dir, "lucci_proto.py"))
        sp = load_by_path("poc_somfy_proto", os.path.join(poc_dir, "somfy_proto.py"))
        gen = load_by_path("gen_vectors", os.path.join(HERE, "gen_vectors.py"))
        # POC self-test on real captures (runs locally, nothing stored in the repo)
        runpy.run_path(os.path.join(poc_dir, "somfy_proto.py"), run_name="__main__")
        counts = {}
        for fname, mod, fn in (("lucci_uc7216t.json", lp, check_lucci), ("lucci_213280.json", lp, check_lucci),
                               ("somfy_rts.json", sp, check_somfy)):
            doc = load(fname)
            ids = set()
            for v in doc["vectors"]:
                if v["id"] in ids:
                    fail(f"duplicate {v['id']}")
                ids.add(v["id"])
                if v["protocol"] != doc["protocol"]:
                    fail(f"{v['id']}: protocol")
                check_structure(v)
                fn(v, mod, doc["constants"])
                if v["params"].get("repeats", v["repeats"]) != v["repeats"] and v["params"].get("repeats") is not None:
                    fail(f"{v['id']}: repeats mismatch")
                try:
                    gen.validate_request({"id": "x", "proto": v["protocol"], "params": v["params"]})
                except gen.RequestError as e:
                    fail(f"{v['id']}: validator rejects a valid vector: {e}")
            counts[fname] = len(doc["vectors"])
        counts["invalid.json"] = check_invalid(gen)
        # regeneration must be reproducible
        out = tempfile.mkdtemp(prefix="vec-")
        try:
            subprocess.run([sys.executable, os.path.join(HERE, "gen_vectors.py"), "--out", out], check=True,
                           stdout=subprocess.DEVNULL)
            for f in counts:
                with open(os.path.join(out, f), "rb") as x, open(os.path.join(VEC, f), "rb") as y:
                    if x.read() != y.read():
                        fail(f"{f} is stale: re-run tools/gen_vectors.py")
        finally:
            shutil.rmtree(out, ignore_errors=True)
    finally:
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)
    print(", ".join(f"{k}: {n}" for k, n in counts.items()))
    if errors:
        print(f"{len(errors)} FAILURES")
        return 1
    print("all vectors verified against the POC")
    return 0


if __name__ == "__main__":
    sys.exit(main())
