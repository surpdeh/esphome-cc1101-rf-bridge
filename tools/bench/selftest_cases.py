#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Hostile / invalid request table of the bench self-test firmware (examples/bench-selftest.yaml).

Single source of truth: `gen_selftest_data.py` turns CASES into examples/packages/selftest_data.h (flash tables for the
firmware), and the host-side log analysis (`analyze_log.py`) reads the same list to know what each `INJ H <n>` line was.
Stdlib only. All values are synthetic.

A case is (note, topic, payload_bytes, expect). topic: 'tx' (tx/set), 'cfg' (config/set), 'pre_cfg' (a valid short
tx request is injected first, then this config/set, so the queue is not empty). Payload bytes may contain a single
b'\\x01' marker that the firmware replaces by `pad` filler characters (to build oversize payloads without storing them).
expect: error code name, 'ok' (accepted), or one of the pseudo codes ANY (accepted or rejected, but no crash), REJECT
(any rejection), OKBUSY (ok or busy: depends on whether a transmission is still queued), 'flood'.
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))

# Numeric codes, index = value used in the firmware tables and in the status counters
CODES = ["ok", "bad_params", "unknown_protocol", "unknown_button", "out_of_range", "busy", "too_large", "unsupported"]
PSEUDO = {"ANY": 255, "REJECT": 254, "OKBUSY": 253, "flood": 252}


def code_num(name):
    return CODES.index(name) if name in CODES else PSEUDO[name]


def code_name(n):
    return CODES[n] if n < len(CODES) else {v: k for k, v in PSEUDO.items()}[n]


def _j(o):
    return json.dumps(o, separators=(",", ":")).encode()


UC = {"id": "x1", "proto": "lucci_uc7216t", "params": {"dip": "1-0-1-0", "button": "OFF", "repeats": 1}}
T2 = {"id": "x2", "proto": "lucci_213280", "params": {"remote_id": "0xF00D", "button": "POWER", "repeats": 1}}
RT = {"id": "x3", "proto": "somfy_rts", "params": {"address": "0xABCDEF", "counter": 7, "command": "my", "repeats": 0}}


def _with(base, **top):
    d = json.loads(json.dumps(base))
    d.update(top)
    return d


def invalid_json_cases():
    path = os.path.join(HERE, "..", "..", "tests", "vectors", "invalid.json")
    with open(path) as f:
        doc = json.load(f)
    out = []
    for c in doc["cases"]:
        payload = c["raw"].encode() if "raw" in c else _j(c["request"])
        out.append(("%s %s" % (c["id"], c["note"]), "tx", payload, c["expect_error"]))
    return out


def extra_cases():
    c = []
    add = lambda note, topic, payload, expect: c.append((note, topic, payload, expect))
    # ---- oversize (max_payload 512): the filler marker \x01 is replaced by `pad` bytes on the board
    pre = b'{"id":"big","proto":"lucci_uc7216t","params":{"dip":"1-0-1-0","button":"OFF","repeats":1},"pad":"'
    add("oversize 513 B", "tx", pre + b"\x01" + b'"}', "too_large")        # pad chosen by the generator (see PADS)
    add("oversize 2100 B", "tx", pre + b"\x01" + b'"}', "too_large")
    add("oversize 4000 B", "tx", pre + b"\x01" + b'"}', "too_large")
    add("oversize 4000 B garbage", "tx", b"\x01", "too_large")
    add("oversize config 1500 B", "cfg", b'{"id":"c","rx":true,"pad":"\x01"}', "too_large")
    add("exactly max_payload (512) invalid content", "tx", b"{" + b" " * 510 + b"}", "bad_params")
    # ---- id handling
    for note, idv in (("id 1 byte", "a"), ("id 64 bytes", "i" * 64)):
        add(note + " (valid request, accepted)", "tx", _j(_with(UC, id=idv)), "ok")
    add("id 200 bytes", "tx", _j(_with(UC, id="j" * 200)), "bad_params")
    add("id with control characters", "tx", _j(_with(UC, id="a\x01b\x07c\x1b[2Jd")), "ok")
    add("id with CR LF", "tx", _j(_with(UC, id="line1\r\nline2")), "ok")
    add("id with NUL (truncated by the parser)", "tx", b'{"id":"x\\u0000y","proto":"lucci_uc7216t","params":{"dip":"1-0-1-0","button":"OFF","repeats":1}}', "ANY")
    add("id with quote and backslash", "tx", _j(_with(UC, id='q"b\\s')), "ok")
    add("id looks like a result line", "tx", _j(_with(UC, id="x: ok, 1 frames, 1 ms", proto="nope")), "unknown_protocol")
    add("id with 4-byte UTF-8", "tx", _j(_with(UC, id="\U0001f600é")), "ok")
    add("id invalid UTF-8 bytes", "tx", b'{"id":"\xff\xfe\xc0\xaf","proto":"zzz","params":{}}', "unknown_protocol")
    add("id control chars, rejected request", "tx", _j(_with(UC, id="\x01\x02\x1b[31mred\r\n", proto="nope")), "unknown_protocol")
    add("whole payload invalid UTF-8", "tx", b'\xff\xfe\xfd{"id":"u"}', "bad_params")
    add("UTF-8 BOM prefix", "tx", b"\xef\xbb\xbf" + _j(UC), "ANY")
    add("embedded NUL byte", "tx", b'{"id":"n\x00","proto":"lucci_uc7216t","params":{}}', "ANY")
    # ---- numbers
    big = lambda **p: _j(_with(RT, params=dict(RT["params"], **p)))
    add("counter 1e999", "tx", b'{"id":"n1","proto":"somfy_rts","params":{"address":"0xABCDEF","counter":1e999,"command":"my"}}', "REJECT")
    add("counter 99999999999999999999", "tx", b'{"id":"n2","proto":"somfy_rts","params":{"address":"0xABCDEF","counter":99999999999999999999,"command":"my"}}', "REJECT")
    add("counter -9223372036854775808", "tx", b'{"id":"n3","proto":"somfy_rts","params":{"address":"0xABCDEF","counter":-9223372036854775808,"command":"my"}}', "REJECT")
    add("counter 0x10 as hex number", "tx", b'{"id":"n4","proto":"somfy_rts","params":{"address":"0xABCDEF","counter":0x10,"command":"my"}}', "bad_params")
    add("counter NaN", "tx", b'{"id":"n5","proto":"somfy_rts","params":{"address":"0xABCDEF","counter":NaN,"command":"my"}}', "REJECT")
    add("counter 1e2 (float form of 100)", "tx", big(counter=1e2), "bad_params")
    add("repeats 4294967296", "tx", b'{"id":"n6","proto":"lucci_213280","params":{"remote_id":"0xFFFF","button":"POWER","repeats":4294967296}}', "out_of_range")
    add("repeats 9223372036854775807", "tx", b'{"id":"n7","proto":"lucci_213280","params":{"remote_id":"0xFFFF","button":"POWER","repeats":9223372036854775807}}', "out_of_range")
    add("address 0x with 100 digits", "tx", _j(_with(RT, params={"address": "0x" + "F" * 100, "counter": 1, "command": "my"})), "bad_params")
    add("remote_id lower-case hex accepted", "tx", _j(_with(T2, params={"remote_id": "0xf00d", "button": "POWER", "repeats": 1})), "ok")
    # ---- structure
    add("empty object", "tx", b"{}", "bad_params")
    add("object with only id", "tx", b'{"id":"e"}', "bad_params")
    add("whitespace only", "tx", b" \t\r\n ", "bad_params")
    add("deep nesting 100 arrays", "tx", b"[" * 100 + b"]" * 100, "bad_params")
    add("deep nesting 60 objects", "tx", b'{"a":' * 60 + b"1" + b"}" * 60, "bad_params")
    add("unterminated string", "tx", b'{"id":"u","proto":"lucci_uc7216t', "bad_params")
    add("truncated mid-object", "tx", _j(UC)[:40], "bad_params")
    add("trailing comma", "tx", b'{"id":"t","proto":"lucci_uc7216t","params":{"dip":"1-0-1-0","button":"OFF",},}', "ANY")
    add("comments in JSON", "tx", b'{"id":"c"/*x*/,"proto":"zzz","params":{}}', "ANY")
    add("single quotes", "tx", b"{'id':'s','proto':'lucci_uc7216t','params':{}}", "bad_params")
    add("proto is an object", "tx", b'{"id":"j","proto":{"a":[1,2,{"b":null}]},"params":{}}', "bad_params")
    add("nested junk in params", "tx", b'{"id":"j","proto":"somfy_rts","params":{"address":{"a":{"b":[1,[2,[3]]]}},"counter":1,"command":"up"}}', "bad_params")
    add("extra nested top-level field (ignored)", "tx", b'{"id":"j","proto":"lucci_uc7216t","params":{"dip":"1-0-1-0","button":"OFF","repeats":1},"x":{"y":[[[]]]}}', "ok")
    add("params nested twice", "tx", b'{"id":"j","proto":"lucci_uc7216t","params":{"params":{"dip":"1-0-1-0","button":"OFF"}}}', "bad_params")
    add("array of requests", "tx", b"[" + _j(UC) + b"," + _j(UC) + b"]", "bad_params")
    many = {"id": "m", "proto": "lucci_uc7216t", "params": dict({"dip": "1-0-1-0", "button": "OFF"}, **{"k%d" % i: i for i in range(40)})}
    add("40 unknown params", "tx", _j(many), "bad_params")
    add("200-char key names", "tx", _j({"id": "k", "proto": "lucci_uc7216t", "params": {"d" * 200: 1}}), "bad_params")
    # ---- duplicated keys (ArduinoJson: the last value wins; the result must be consistent, never a crash)
    add("duplicate id", "tx", b'{"id":"d1","id":"d2","proto":"lucci_uc7216t","params":{"dip":"1-0-1-0","button":"OFF","repeats":1}}', "ok")
    add("duplicate proto, last invalid", "tx", b'{"id":"d3","proto":"lucci_uc7216t","proto":"nope","params":{"dip":"1-0-1-0","button":"OFF"}}', "ANY")
    add("duplicate button, last invalid", "tx", b'{"id":"d4","proto":"lucci_uc7216t","params":{"dip":"1-0-1-0","button":"OFF","button":"BOGUS"}}', "ANY")
    add("duplicate params object", "tx", b'{"id":"d5","proto":"lucci_uc7216t","params":{},"params":{"dip":"1-0-1-0","button":"OFF","repeats":1}}', "ANY")
    add("duplicate repeats, one too large", "tx", b'{"id":"d6","proto":"lucci_uc7216t","params":{"dip":"1-0-1-0","button":"OFF","repeats":1,"repeats":61}}', "ANY")
    # ---- config/set
    cfg = lambda **k: _j(k)
    add("config rx on", "cfg", cfg(id="c1", rx=True), "ok")
    add("config rx off", "cfg", cfg(id="c2", rx=False), "ok")
    add("config rx on again", "cfg", cfg(id="c3", rx=True), "ok")
    add("config power -20 (idle: ok, busy while tx queued)", "cfg", cfg(id="c4", power_dbm=-20), "OKBUSY")
    add("config power -25 then idle", "cfg", cfg(id="c5", power_dbm=-25), "OKBUSY")
    add("config power -20 restore", "cfg", cfg(id="c6", power_dbm=-20), "OKBUSY")
    add("config power while tx queued", "pre_cfg", cfg(id="c7", power_dbm=-20), "busy")
    add("config freq while tx queued", "pre_cfg", cfg(id="c8", freq_mhz=433.98), "busy")
    add("config freq 100 MHz", "cfg", cfg(id="c9", freq_mhz=100), "out_of_range")
    add("config freq 0", "cfg", cfg(id="c10", freq_mhz=0), "out_of_range")
    add("config freq -433.92", "cfg", cfg(id="c11", freq_mhz=-433.92), "out_of_range")
    add("config freq 1e30", "cfg", b'{"id":"c12","freq_mhz":1e30}', "out_of_range")
    add("config freq 465 (gap above 464)", "cfg", cfg(id="c13", freq_mhz=465), "out_of_range")
    add("config freq 2400", "cfg", cfg(id="c14", freq_mhz=2400), "out_of_range")
    add("config freq string", "cfg", cfg(id="c15", freq_mhz="433.92"), "bad_params")
    add("config freq null", "cfg", cfg(id="c16", freq_mhz=None), "bad_params")
    add("config power 12", "cfg", cfg(id="c17", power_dbm=12), "out_of_range")
    add("config power -31", "cfg", cfg(id="c18", power_dbm=-31), "out_of_range")
    add("config power 1e9", "cfg", b'{"id":"c19","power_dbm":1e9}', "out_of_range")
    add("config power string", "cfg", cfg(id="c20", power_dbm="-10"), "bad_params")
    add("config power bool", "cfg", cfg(id="c21", power_dbm=True), "bad_params")
    add("config valid freq + invalid power (atomic)", "cfg", cfg(id="c22", freq_mhz=433.92, power_dbm=99), "out_of_range")
    add("config rx + invalid power (atomic)", "cfg", cfg(id="c23", rx=False, power_dbm=99), "out_of_range")
    add("config rx string", "cfg", cfg(id="c24", rx="yes"), "bad_params")
    add("config rx number", "cfg", cfg(id="c25", rx=1), "bad_params")
    add("config unknown field", "cfg", cfg(id="c26", foo=1), "bad_params")
    add("config empty object", "cfg", b"{}", "bad_params")
    add("config only id", "cfg", cfg(id="c27"), "bad_params")
    add("config id empty", "cfg", cfg(id="", rx=True), "bad_params")
    add("config id too long", "cfg", cfg(id="z" * 65, rx=True), "bad_params")
    add("config id number", "cfg", cfg(id=5, rx=True), "bad_params")
    add("config not JSON", "cfg", b"{nope", "bad_params")
    add("config array", "cfg", b"[1]", "bad_params")
    add("config empty payload", "cfg", b"", "bad_params")
    add("config id control chars", "cfg", cfg(id="\x01\x1b[0m\r\n", power_dbm=-20, rx=True, foo=1), "bad_params")
    add("config tx-style payload", "cfg", _j(UC), "bad_params")
    add("tx/set with a config payload", "tx", cfg(id="c28", rx=True), "bad_params")
    # ---- floods (the schedule injects the requests back to back in one tick; see selftest.h)
    add("flood 12 valid requests (4 accepted, 8 busy)", "flood", b"", "flood")
    add("flood 12 valid requests (4 accepted, 8 busy), again", "flood", b"", "flood")
    add("flood 12 rejected requests", "flood_bad", b"", "bad_params")
    return c


PADS = {"oversize 513 B": 513, "oversize 2100 B": 2100, "oversize 4000 B": 4000, "oversize 4000 B garbage": 4000,
        "oversize config 1500 B": 1500}


def build():
    """[(note, topic, payload_bytes, pad, expect_name)] with each oversize payload sized as named."""
    out = []
    for note, topic, payload, expect in invalid_json_cases() + extra_cases():
        pad = 0
        if b"\x01" in payload and note in PADS:
            # total length = len(payload) - 1 + pad  ==  wanted size
            pad = PADS[note] - (len(payload) - 1)
            assert pad > 0, note
        out.append((note, topic, payload, pad, expect))
    return out


def validate_against_reference(cases):
    """Cross-check the table's expectations against tools/gen_vectors.validate_request (tx cases only)."""
    import gen_vectors as g
    bad = []
    for note, topic, payload, pad, expect in cases:
        if topic != "tx" or pad or b"\x01" in payload or expect not in g.ERROR_CODES:
            continue
        try:
            req = json.loads(payload.decode("utf-8"))
        except UnicodeDecodeError:
            continue
        except ValueError:
            code = "bad_params"
        else:
            try:
                g.validate_request(req)
                code = "ok"
            except g.RequestError as e:
                code = e.code
        if code != expect:
            bad.append((note, expect, code))
    return bad


if __name__ == "__main__":
    cs = build()
    print(len(cs), "cases")
    for b in validate_against_reference(cs):
        print("reference disagrees:", b)
