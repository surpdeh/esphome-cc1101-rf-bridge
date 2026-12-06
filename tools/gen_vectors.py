#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Generate the golden test vectors in tests/vectors/ (stdlib only).

This file holds an independent encoder for every protocol plus the reference request
validator (`validate_request`) that defines what the firmware must accept or reject.
tools/check_vectors.py cross-checks the output against the owner's proof-of-concept code.

Usage: python3 tools/gen_vectors.py [--out DIR]
Format: see tests/vectors/SCHEMA.md. Output is deterministic.
"""
import argparse
import json
import os
import re
import sys

SCHEMA_VERSION = 1

# --------------------------------------------------------------------------- constants
UC_T = 337
UC_GAP_UNITS = 35
UC_BITS = 12
UC_BUTTONS = {"HI": 0x20, "MED": 0x10, "LOW": 0x08, "OFF": 0x02, "LIGHT": 0x01}
UC_RELEASES = 3
UC_DEFAULT_REPEATS = 20
UC_REPEATS_RANGE = (1, 60)

T213_T = 350
T213_GAP_UNITS = 30
T213_BITS = 24
T213_BUTTONS = {"POWER": 0xDF, "LIGHT": 0x9F, "REVERSE": 0x2F, "SPEED1": 0x3F, "SPEED2": 0x67,
                "SPEED3": 0xBF, "SPEED4": 0xAF, "SPEED5": 0x6B, "SPEED6": 0x7F}
T213_DEFAULT_REPEATS = 15
T213_REPEATS_RANGE = (1, 60)

RTS_HALF = 640
RTS_WAKE_HIGH, RTS_WAKE_LOW = 10200, 17200
RTS_HWSYNC = 2500
RTS_SWSYNC_HIGH, RTS_SWSYNC_LOW = 4800, 640
RTS_GAP = 27500
RTS_HWSYNC_FIRST, RTS_HWSYNC_REPEAT = 2, 7
RTS_COMMANDS = {"my": 0x1, "stop": 0x1, "up": 0x2, "my+up": 0x3, "down": 0x4, "my+down": 0x5,
                "up+down": 0x6, "prog": 0x8, "sun+flag": 0x9, "flag": 0xA}
RTS_DEFAULT_REPEATS = 2
RTS_REPEATS_RANGE = (0, 32)

ERROR_CODES = ("bad_params", "unknown_protocol", "unknown_button", "out_of_range")
PROTOCOLS = ("lucci_uc7216t", "lucci_213280", "somfy_rts")


# --------------------------------------------------------------------------- helpers
def merge(pulses):
    """Signed-int pulse list from (level, us) pairs, merging adjacent equal levels."""
    out = []
    for lv, d in pulses:
        v = d if lv else -d
        if out and (out[-1] > 0) == bool(lv):
            out[-1] += v
        else:
            out.append(v)
    return out


def bits_of(value, n):
    return [(value >> (n - 1 - i)) & 1 for i in range(n)]


def parse_dip(s):
    return [int(c) for c in s.split("-")]


# --------------------------------------------------------------------------- Lucci
def pwm_frame(bits, unit, gap_units):
    """sync 1T high; bit 0 = 2T low + 1T high; bit 1 = 1T low + 2T high; gap low."""
    p = [(1, unit)]
    for b in bits:
        p += [(0, unit), (1, 2 * unit)] if b else [(0, 2 * unit), (1, unit)]
    p.append((0, gap_units * unit))
    return merge(p)


def uc7216t_value(dip, button):
    """12-bit frame value: 1, 4 DIP bits (ON = 1, as printed), 0, 6-bit one-hot button."""
    code = 0 if button == "release" else UC_BUTTONS[button]
    d = parse_dip(dip)
    return (1 << 11) | (d[0] << 10) | (d[1] << 9) | (d[2] << 8) | (d[3] << 7) | code


def encode_uc7216t(params):
    reps = params.get("repeats", UC_DEFAULT_REPEATS)
    val, rel = uc7216t_value(params["dip"], params["button"]), uc7216t_value(params["dip"], "release")
    frames = [pwm_frame(bits_of(val, UC_BITS), UC_T, UC_GAP_UNITS) for _ in range(reps)]
    frames += [pwm_frame(bits_of(rel, UC_BITS), UC_T, UC_GAP_UNITS) for _ in range(UC_RELEASES)]
    return {"repeats": reps, "releases": UC_RELEASES, "frame_bits": UC_BITS,
            "frame_bytes": val.to_bytes(2, "big").hex().upper(),
            "release_frame_bytes": rel.to_bytes(2, "big").hex().upper()}, frames


def encode_213280(params):
    reps = params.get("repeats", T213_DEFAULT_REPEATS)
    val = (int(params["remote_id"], 16) << 8) | T213_BUTTONS[params["button"]]
    frames = [pwm_frame(bits_of(val, T213_BITS), T213_T, T213_GAP_UNITS) for _ in range(reps)]
    return {"repeats": reps, "releases": 0, "frame_bits": T213_BITS,
            "frame_bytes": val.to_bytes(3, "big").hex().upper()}, frames


# --------------------------------------------------------------------------- Somfy RTS
def rts_plain(cmd, counter, address, key):
    b = [key, cmd << 4, counter >> 8, counter & 0xFF, address & 0xFF, (address >> 8) & 0xFF, address >> 16]
    x = 0
    for byte in b:
        x ^= (byte >> 4) ^ (byte & 0xF)
    b[1] |= x  # checksum nibble makes the XOR of all 14 nibbles zero
    return bytes(b)


def rts_scramble(plain):
    out = [plain[0]]
    for i in range(1, 7):
        out.append(plain[i] ^ out[i - 1])
    return bytes(out)


def rts_frame(tx, first):
    p = []
    if first:
        p += [(1, RTS_WAKE_HIGH), (0, RTS_WAKE_LOW)]
    for _ in range(RTS_HWSYNC_FIRST if first else RTS_HWSYNC_REPEAT):
        p += [(1, RTS_HWSYNC), (0, RTS_HWSYNC)]
    p += [(1, RTS_SWSYNC_HIGH), (0, RTS_SWSYNC_LOW)]
    for byte in tx:
        for bit in bits_of(byte, 8):
            p += [(0, RTS_HALF), (1, RTS_HALF)] if bit else [(1, RTS_HALF), (0, RTS_HALF)]
    p.append((0, RTS_GAP))
    return merge(p)


def rts_default_key(counter):
    return 0xA0 | ((counter + 1) & 0xF)


def encode_rts(params):
    reps = params.get("repeats", RTS_DEFAULT_REPEATS)
    counter, addr = params["counter"], int(params["address"], 16)
    key = params["key"] if "key" in params else rts_default_key(counter)
    plain = rts_plain(RTS_COMMANDS[params["command"]], counter, addr, key)
    tx = rts_scramble(plain)
    frames = [rts_frame(tx, True)] + [rts_frame(tx, False) for _ in range(reps)]
    return {"repeats": reps, "releases": 0, "frame_bits": 56, "frame_bytes": tx.hex().upper(),
            "plain_bytes": plain.hex().upper()}, frames


ENCODERS = {"lucci_uc7216t": encode_uc7216t, "lucci_213280": encode_213280, "somfy_rts": encode_rts}


# --------------------------------------------------------------------------- reference validator
class RequestError(Exception):
    def __init__(self, code, msg):
        super().__init__(msg)
        self.code = code


_HEX = re.compile(r"^0[xX][0-9a-fA-F]{1,8}$")
_DIP = re.compile(r"^[01]-[01]-[01]-[01]$")
_FIELDS = {"lucci_uc7216t": ({"dip", "button"}, {"repeats"}),
           "lucci_213280": ({"remote_id", "button"}, {"repeats"}),
           "somfy_rts": ({"address", "counter", "command"}, {"repeats", "key"})}


def _int(v, name):
    if type(v) is not int:  # bool is rejected too
        raise RequestError("bad_params", f"{name} must be an integer")
    return v


def _hex(v, name, maxval):
    if not isinstance(v, str) or not _HEX.match(v):
        raise RequestError("bad_params", f"{name} must be a 0x-prefixed hex string (1-8 digits)")
    n = int(v, 16)
    if n > maxval:
        raise RequestError("out_of_range", f"{name} out of range")
    return n


def validate_request(req):
    """Reference semantics of a tx/set payload (already JSON-decoded).

    Returns (protocol, params dict). Raises RequestError(code, msg).
    Check order: structure, proto, field names/types/format, button/command names, ranges."""
    if not isinstance(req, dict):
        raise RequestError("bad_params", "request must be an object")
    rid = req.get("id")
    if not isinstance(rid, str) or not 1 <= len(rid) <= 64:
        raise RequestError("bad_params", "id must be a string of 1..64 characters")
    proto = req.get("proto")
    if not isinstance(proto, str):
        raise RequestError("bad_params", "proto must be a string")
    if proto not in PROTOCOLS:
        raise RequestError("unknown_protocol", proto)
    params = req.get("params")
    if not isinstance(params, dict):
        raise RequestError("bad_params", "params must be an object")
    required, optional = _FIELDS[proto]
    for k in params:
        if k not in required and k not in optional:
            raise RequestError("bad_params", f"unknown field {k}")
    for k in required:
        if k not in params:
            raise RequestError("bad_params", f"missing field {k}")
    # types and formats first (hex fields are range-checked later), then names, then ranges
    if proto == "lucci_uc7216t":
        if not isinstance(params["dip"], str) or not _DIP.match(params["dip"]):
            raise RequestError("bad_params", "dip must look like 0-1-0-1")
    elif proto == "lucci_213280":
        _hex(params["remote_id"], "remote_id", 0xFFFFFFFF)
    else:
        _hex(params["address"], "address", 0xFFFFFFFF)
        _int(params["counter"], "counter")
        if not isinstance(params["command"], str):
            raise RequestError("bad_params", "command must be a string")
    if proto != "somfy_rts" and not isinstance(params["button"], str):
        raise RequestError("bad_params", "button must be a string")
    for k in ("repeats", "key"):
        if k in params:
            _int(params[k], k)
    if proto == "somfy_rts":
        if params["command"] not in RTS_COMMANDS:
            raise RequestError("unknown_button", "unknown command")
    else:
        table = UC_BUTTONS if proto == "lucci_uc7216t" else T213_BUTTONS
        if params["button"] not in table:
            raise RequestError("unknown_button", "unknown button")
    if proto == "lucci_213280":
        _hex(params["remote_id"], "remote_id", 0xFFFF)
    if proto == "somfy_rts":
        _hex(params["address"], "address", 0xFFFFFF)
        if not 0 <= params["counter"] <= 0xFFFF:
            raise RequestError("out_of_range", "counter")
        if "key" in params and not 0 <= params["key"] <= 0xFF:
            raise RequestError("out_of_range", "key")
    lo, hi = {"lucci_uc7216t": UC_REPEATS_RANGE, "lucci_213280": T213_REPEATS_RANGE,
              "somfy_rts": RTS_REPEATS_RANGE}[proto]
    if "repeats" in params and not lo <= params["repeats"] <= hi:
        raise RequestError("out_of_range", "repeats")
    return proto, dict(params)


# --------------------------------------------------------------------------- vector assembly
def make_vector(vid, proto, params, note=""):
    validate_request({"id": "x", "proto": proto, "params": params})
    meta, frames = ENCODERS[proto](params)
    bounds, pulses = [0], []
    for f in frames:
        pulses += f
        bounds.append(len(pulses))
    v = {"id": vid, "protocol": proto, "params": params}
    if note:
        v["note"] = note
    v.update(meta)
    v["frame_bounds"] = bounds
    v["total_us"] = sum(abs(p) for p in pulses)
    v["pulses"] = pulses
    return v


def uc_vectors():
    out = []
    dips = [f"{(n >> 3) & 1}-{(n >> 2) & 1}-{(n >> 1) & 1}-{n & 1}" for n in range(16)]
    for dip in dips:
        for btn in UC_BUTTONS:
            out.append(make_vector(f"uc-{dip}-{btn}-r2", "lucci_uc7216t",
                                   {"dip": dip, "button": btn, "repeats": 2}))
    for btn in UC_BUTTONS:  # default repeats (20 + 3 releases), no repeats param
        out.append(make_vector(f"uc-1-1-1-1-{btn}-default", "lucci_uc7216t", {"dip": "1-1-1-1", "button": btn},
                               "repeats omitted: default 20 button frames + 3 release frames"))
    for r in (1, 3, 60):
        out.append(make_vector(f"uc-0-1-1-0-HI-r{r}", "lucci_uc7216t", {"dip": "0-1-1-0", "button": "HI", "repeats": r}))
    return out


def t213_vectors():
    out = []
    ids = ["0x0000", "0x0001", "0x00FF", "0x0100", "0x7FFF", "0x8000", "0xA5A5", "0xFF00", "0xFFFF", "0x1234"]
    for rid in ids:
        for btn in T213_BUTTONS:
            out.append(make_vector(f"t213-{rid}-{btn}-r2", "lucci_213280",
                                   {"remote_id": rid, "button": btn, "repeats": 2}))
    for btn in T213_BUTTONS:
        out.append(make_vector(f"t213-0xFFFF-{btn}-default", "lucci_213280", {"remote_id": "0xFFFF", "button": btn},
                               "repeats omitted: default 15 frames"))
    for r in (1, 3, 60):
        out.append(make_vector(f"t213-0x1234-SPEED3-r{r}", "lucci_213280",
                               {"remote_id": "0x1234", "button": "SPEED3", "repeats": r}))
    out.append(make_vector("t213-lowercase-hex", "lucci_213280", {"remote_id": "0xa5a5", "button": "POWER", "repeats": 1},
                           "lowercase hex digits are accepted; same frame as 0xA5A5"))
    out.append(make_vector("t213-short-hex", "lucci_213280", {"remote_id": "0x1", "button": "POWER", "repeats": 1},
                           "short hex accepted; same frame as 0x0001"))
    return out


def rts_vectors():
    out = []
    cmds = list(RTS_COMMANDS)
    counters = [0, 1, 0x0F, 0x10, 0xFF, 0x100, 0x7FFF, 0xFFFF, 1234]
    for addr in ("0xABCDEF", "0x123456"):
        for c in cmds:
            for n in counters:
                out.append(make_vector(f"rts-{addr}-{c}-{n}-r1", "somfy_rts",
                                       {"address": addr, "counter": n, "command": c, "repeats": 1}))
    for addr in ("0x000000", "0xFFFFFF", "0x000001", "0x800000"):
        for c in cmds:
            for n in (0, 0xFFFF):
                out.append(make_vector(f"rts-{addr}-{c}-{n}-r1", "somfy_rts",
                                       {"address": addr, "counter": n, "command": c, "repeats": 1}))
    for r in (0, 1, 2, 3):
        out.append(make_vector(f"rts-up-r{r}", "somfy_rts",
                               {"address": "0xABCDEF", "counter": 1234, "command": "up", "repeats": r}))
    out.append(make_vector("rts-down-default", "somfy_rts", {"address": "0xABCDEF", "counter": 77, "command": "down"},
                           "repeats omitted: default 2 repeat frames"))
    for r in (16, 32):
        out.append(make_vector(f"rts-prog-r{r}", "somfy_rts",
                               {"address": "0x123456", "counter": 5, "command": "prog", "repeats": r}))
    for key in (0x00, 0x01, 0x5A, 0xA0, 0xA5, 0xAF, 0xFF):
        for cmd in ("up", "prog"):
            out.append(make_vector(f"rts-key-{key:02X}-{cmd}", "somfy_rts",
                                   {"address": "0xABCDEF", "counter": 0x0100, "command": cmd, "repeats": 1, "key": key},
                                   "explicit key byte overrides the default 0xA0|((counter+1)&0xF)"))
    out.append(make_vector("rts-lowercase-hex", "somfy_rts",
                           {"address": "0xabcdef", "counter": 3, "command": "up", "repeats": 1},
                           "lowercase hex accepted; same frame as 0xABCDEF"))
    out.append(make_vector("rts-short-hex", "somfy_rts", {"address": "0x1", "counter": 3, "command": "up", "repeats": 1},
                           "short hex accepted; same frame as 0x000001"))
    return out


# --------------------------------------------------------------------------- invalid vectors
def invalid_vectors():
    def uc(**p):
        return {"id": "t1", "proto": "lucci_uc7216t", "params": dict({"dip": "1-1-1-1", "button": "HI"}, **p)}

    def t2(**p):
        return {"id": "t1", "proto": "lucci_213280",
                "params": dict({"remote_id": "0x1234", "button": "POWER"}, **p)}

    def rt(**p):
        return {"id": "t1", "proto": "somfy_rts",
                "params": dict({"address": "0xABCDEF", "counter": 1, "command": "up"}, **p)}

    cases = []

    def add(note, req, code, raw=None):
        e = {"note": note, "expect_error": code}
        if raw is not None:
            e["raw"] = raw
        else:
            e["request"] = req
        cases.append(e)

    # structure
    add("not JSON", None, "bad_params", raw="{not json")
    add("empty payload", None, "bad_params", raw="")
    add("JSON array", None, "bad_params", raw="[1,2,3]")
    add("JSON string", None, "bad_params", raw='"hello"')
    add("JSON null", None, "bad_params", raw="null")
    add("missing id", {"proto": "lucci_uc7216t", "params": {"dip": "1-1-1-1", "button": "HI"}}, "bad_params")
    add("id not a string", dict(uc(), id=5), "bad_params")
    add("id empty", dict(uc(), id=""), "bad_params")
    add("id too long (65)", dict(uc(), id="a" * 65), "bad_params")
    add("missing proto", {"id": "t1", "params": {}}, "bad_params")
    add("proto not a string", dict(uc(), proto=7), "bad_params")
    add("missing params", {"id": "t1", "proto": "lucci_uc7216t"}, "bad_params")
    add("params is a list", dict(uc(), params=[]), "bad_params")
    add("params null", dict(uc(), params=None), "bad_params")
    # protocol
    for p in ("foo", "", "LUCCI_UC7216T", "lucci", "somfy", "lucci_uc7216t ", "rts"):
        add(f"unknown protocol {p!r}", dict(uc(), proto=p), "unknown_protocol")
    # uc7216t
    for d in ("2-0-0-0", "0-0-0", "0-0-0-0-1", "", "a-b-c-d", "0 0 0 1", "1111", "0_0_0_1", "0-0-0-1 ", "-0-0-0-1",
              "00-0-0-1", "1-1-1-"):
        add(f"uc7216t bad dip {d!r}", uc(dip=d), "bad_params")
    for d in (1111, None, True, ["1", "1", "1", "1"], [1, 1, 1, 1]):
        add(f"uc7216t dip wrong type {d!r}", uc(dip=d), "bad_params")
    for b in ("TURBO", "hi", "Hi", "", "POWER", "SPEED1", "RELEASE", "release", "HI ", "REVERSE"):
        add(f"uc7216t unknown button {b!r}", uc(button=b), "unknown_button")
    for b in (5, None, ["HI"], True):
        add(f"uc7216t button wrong type {b!r}", uc(button=b), "bad_params")
    add("uc7216t missing dip", {"id": "t1", "proto": "lucci_uc7216t", "params": {"button": "HI"}}, "bad_params")
    add("uc7216t missing button", {"id": "t1", "proto": "lucci_uc7216t", "params": {"dip": "1-1-1-1"}}, "bad_params")
    add("uc7216t unknown field", uc(foo=1), "bad_params")
    add("uc7216t carries a 213280 field", uc(remote_id="0x1234"), "bad_params")
    add("uc7216t key is not a field", uc(key=1), "bad_params")
    for r in (0, -1, 61, 1000000):
        add(f"uc7216t repeats {r}", uc(repeats=r), "out_of_range")
    for r in ("3", 2.5, None, True, [2]):
        add(f"uc7216t repeats wrong type {r!r}", uc(repeats=r), "bad_params")
    # 213280
    for r in ("0x10000", "0xFFFFF", "0x1FFFF", "0xFFFFFFFF", "0x00010000"):
        add(f"213280 remote_id out of range {r}", t2(remote_id=r), "out_of_range")
    for r in ("1234", "0x", "0xGHIJ", "12F3", "0x12 34", "", "0x-1", " 0x1234", "0x123456789", "1234h"):
        add(f"213280 bad remote_id {r!r}", t2(remote_id=r), "bad_params")
    for r in (4660, -1, None, 1.5, True):
        add(f"213280 remote_id wrong type {r!r}", t2(remote_id=r), "bad_params")
    for b in ("SPEED0", "SPEED7", "speed3", "HI", "MED", "OFF", "", "Power", "LUCCI"):
        add(f"213280 unknown button {b!r}", t2(button=b), "unknown_button")
    add("213280 button wrong type", t2(button=3), "bad_params")
    add("213280 missing remote_id", {"id": "t1", "proto": "lucci_213280", "params": {"button": "POWER"}}, "bad_params")
    add("213280 carries a dip field", t2(dip="1-1-1-1"), "bad_params")
    for r in (0, -1, 61):
        add(f"213280 repeats {r}", t2(repeats=r), "out_of_range")
    add("213280 repeats string", t2(repeats="2"), "bad_params")
    # somfy
    for a in ("0x1000000", "0x1FFFFFF", "0xFFFFFFFF", "0x12345678"):
        add(f"rts address out of range {a}", rt(address=a), "out_of_range")
    for a in ("ABCDEF", "0x", "0xGHIJKL", "0xAB CD", "", "0x-1", "0X", "#ABCDEF", "0x123456789"):
        add(f"rts bad address {a!r}", rt(address=a), "bad_params")
    for a in (11259375, -1, None, 1.5, True, ["0xABCDEF"]):
        add(f"rts address wrong type {a!r}", rt(address=a), "bad_params")
    for c in (-1, 65536, 65537, 1 << 32, -65536):
        add(f"rts counter out of range {c}", rt(counter=c), "out_of_range")
    for c in ("12", 1.5, None, True, [1], "0x10", 1e3):
        add(f"rts counter wrong type {c!r}", rt(counter=c), "bad_params")
    for c in ("open", "UP", "Up", "close", "", "stop ", "my+my", "7", "toggle", "up+my", "sun", "flag+sun"):
        add(f"rts unknown command {c!r}", rt(command=c), "unknown_button")
    for c in (2, None, ["up"], True):
        add(f"rts command wrong type {c!r}", rt(command=c), "bad_params")
    for k in ("address", "counter", "command"):
        p = {"address": "0xABCDEF", "counter": 1, "command": "up"}
        del p[k]
        add(f"rts missing {k}", {"id": "t1", "proto": "somfy_rts", "params": p}, "bad_params")
    for r in (-1, 33, 100, 1 << 31):
        add(f"rts repeats {r}", rt(repeats=r), "out_of_range")
    for r in ("2", 1.0, None, False):
        add(f"rts repeats wrong type {r!r}", rt(repeats=r), "bad_params")
    for k in (-1, 256, 65535):
        add(f"rts key out of range {k}", rt(key=k), "out_of_range")
    for k in ("0xA0", 1.5, None, True):
        add(f"rts key wrong type {k!r}", rt(key=k), "bad_params")
    add("rts unknown field", rt(rolling=True), "bad_params")
    add("rts carries a dip field", rt(dip="1-1-1-1"), "bad_params")
    add("rts empty params", dict(rt(), params={}), "bad_params")
    for i, c in enumerate(cases):
        c["id"] = f"inv-{i:03d}"
    return cases


# --------------------------------------------------------------------------- output
def dump(path, header, key, items):
    """One vector per line: diffable and compact."""
    lines = ["{"]
    for k, v in header.items():
        lines.append(f"{json.dumps(k)}: {json.dumps(v)},")
    lines.append(f"{json.dumps(key)}: [")
    lines.append(",\n".join(json.dumps(it, separators=(",", ":")) for it in items))
    lines += ["]", "}"]
    with open(path, "w", newline="\n") as f:
        f.write("\n".join(lines) + "\n")


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", default=os.path.join(here, "..", "tests", "vectors"))
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    sets = [
        ("lucci_uc7216t.json", "lucci_uc7216t", uc_vectors(),
         {"unit_us": UC_T, "gap_units": UC_GAP_UNITS, "default_repeats": UC_DEFAULT_REPEATS, "releases": UC_RELEASES,
          "repeats_range": UC_REPEATS_RANGE}),
        ("lucci_213280.json", "lucci_213280", t213_vectors(),
         {"unit_us": T213_T, "gap_units": T213_GAP_UNITS, "default_repeats": T213_DEFAULT_REPEATS, "releases": 0,
          "repeats_range": T213_REPEATS_RANGE}),
        ("somfy_rts.json", "somfy_rts", rts_vectors(),
         {"half_bit_us": RTS_HALF, "default_repeats": RTS_DEFAULT_REPEATS, "repeats_range": RTS_REPEATS_RANGE,
          "wakeup_us": [RTS_WAKE_HIGH, RTS_WAKE_LOW], "hwsync_us": RTS_HWSYNC,
          "swsync_us": [RTS_SWSYNC_HIGH, RTS_SWSYNC_LOW], "gap_us": RTS_GAP,
          "hwsync_first": RTS_HWSYNC_FIRST, "hwsync_repeat": RTS_HWSYNC_REPEAT}),
    ]
    for fname, proto, vecs, consts in sets:
        ids = [v["id"] for v in vecs]
        assert len(ids) == len(set(ids)), "duplicate vector ids in " + fname
        dump(os.path.join(a.out, fname), {"schema_version": SCHEMA_VERSION, "protocol": proto, "constants": consts},
             "vectors", vecs)
        print(f"{fname}: {len(vecs)} vectors")
    inv = invalid_vectors()
    dump(os.path.join(a.out, "invalid.json"),
         {"schema_version": SCHEMA_VERSION, "error_codes": list(ERROR_CODES)}, "cases", inv)
    print(f"invalid.json: {len(inv)} cases")
    for c in inv:  # the reference validator must agree with the expectations
        if "raw" in c:
            continue
        try:
            validate_request(c["request"])
        except RequestError as e:
            assert e.code == c["expect_error"], (c, e.code)
        else:
            raise AssertionError(f"accepted: {c}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
