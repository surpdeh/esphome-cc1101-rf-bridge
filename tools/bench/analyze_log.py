#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Analyse the serial log of the self-test firmware (examples/bench-selftest.yaml), written by serial_log.py.

  analyze_log.py LOGFILE [LOGFILE ...] [--since 'YYYY-MM-DD HH:MM:SS'] [--until ...] [--json]

Reports: boots / reset reasons, status-line series (uptime, heap, result counters), heap trend, 'loop took long'
warnings, every hostile case against its expected result code, floods (queue limit, order, no loss / duplicates),
and every valid request against its ok result and the frame count the encoder predicts.
Stdlib only (imports tools/gen_vectors.py and selftest_cases.py from this repository)."""
import argparse
import json
import os
import re
import sys
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, ".."))
import gen_vectors as gv  # noqa: E402
import selftest_cases as sc  # noqa: E402

LINE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3}) (.*)$")
ANSI = re.compile(r"\x1b\[[0-9;]*m")
TAG = re.compile(r"^\[([EWIDVC])\]\[([^:\]]+):\d+\]: (.*)$")
REJ = re.compile(r"^tx (.*): rejected: (\w+)$", re.S)
OKR = re.compile(r"^tx (.*): ok, (\d+) frames, (\d+) ms$", re.S)
OKCONT = re.compile(r"^(.*): ok, (\d+) frames, (\d+) ms$")
LONG = re.compile(r"(\S+) took a long time for an operation \((\d+) ms\), max is (\d+) ms")
KV = re.compile(r"(\w+)=(\S+)")


def ts(s):
    return datetime.strptime(s, "%Y-%m-%d %H:%M:%S.%f").timestamp()


class Ev:
    def __init__(self, t, lvl, tag, msg, raw):
        self.t, self.lvl, self.tag, self.msg, self.raw = t, lvl, tag, msg, raw


def read_events(paths, since=None, until=None):
    evs = []
    for p in paths:
        with open(p, "rb") as f:
            for raw in f:
                line = raw.decode("utf-8", "replace").rstrip("\n")
                m = LINE.match(line)
                if not m:
                    continue
                t = ts(m.group(1))
                if (since and t < since) or (until and t > until):
                    continue
                body = ANSI.sub("", m.group(2))
                tm = TAG.match(body)
                if tm:
                    evs.append(Ev(t, tm.group(1), tm.group(2), tm.group(3), line))
                else:
                    evs.append(Ev(t, "?", "", body, line))
    evs.sort(key=lambda e: e.t)
    return evs


def expected_frames(payload):
    """Frames the encoder predicts for a valid request payload (dict), or None."""
    try:
        meta, frames = gv.ENCODERS[payload["proto"]](payload["params"])
        return len(frames), meta
    except Exception:
        return None


def analyze(evs):
    R = {"boots": [], "status": [], "long_loop": [], "valid": [], "hostile": [], "floods": [], "log_injection": 0,
         "unparsed_results": 0, "notes": []}
    cases = sc.build()
    by_note = {c[0].encode()[:40].decode("latin-1"): i for i, c in enumerate(cases)}
    garbled = 0
    cur = None  # last INJ record that may still receive results
    open_valid = {}  # id -> valid record
    ok_unclaimed = []
    for e in evs:
        m, tag = e.msg, e.tag
        if tag == "st":
            if m.startswith("BOOT "):
                kv = dict(KV.findall(m))
                R["boots"].append({"t": e.t, "n": int(kv.get("n", 0)), "line": m})
            elif m.startswith("ST "):
                kv = {k: v for k, v in KV.findall(m)}
                row = {"t": e.t}
                for k, v in kv.items():
                    if k == "inj":
                        a = v.split("/")
                        row["inj_v"], row["inj_h"], row["inj_f"] = map(int, a)
                    else:
                        try:
                            row[k] = int(v)
                        except ValueError:
                            row[k] = v
                R["status"].append(row)
            elif m.startswith("INJ "):
                p = m.split(" ", 3)
                seq, kind = int(p[1]), p[2]
                if kind == "V":
                    try:
                        pl = json.loads(p[3])
                    except ValueError:
                        pl = None
                    rec = {"seq": seq, "t": e.t, "payload": pl, "id": pl and pl.get("id"), "result": None, "frames": None,
                           "ms": None, "t_ok": None}
                    R["valid"].append(rec)
                    if rec["id"]:
                        open_valid[rec["id"]] = rec
                    cur = None
                elif kind == "H":
                    q = p[3].split(" ", 2)
                    idx = int(q[0])
                    exp = q[1].split("=")[1]
                    rec = {"seq": seq, "t": e.t, "case": idx, "exp": exp, "note": q[2] if len(q) > 2 else "", "results": [],
                           "cfg": False}
                    R["hostile"].append(rec)
                    cur = rec
                elif kind == "F":
                    n = int(re.search(r"n=(\d+)", p[3]).group(1))
                    rec = {"seq": seq, "t": e.t, "n": n, "exp": p[3], "results": [], "ok_ids": [], "busy_ids": [], "bad": []}
                    R["floods"].append(rec)
                    cur = rec
            continue
        if tag == "" and " exp=" in m and ("\ufffd" * 4) in m:
            # an INJ line whose start was corrupted on the serial line (seen while the SDR streams): recover it from the note
            garbled += 1
            mm = re.search(r"exp=(\S+) (.*)$", m)
            idx = by_note.get(mm.group(2)) if mm else None
            if idx is not None:
                rec = {"seq": -1, "t": e.t, "case": idx, "exp": mm.group(1), "note": mm.group(2), "results": [], "cfg": False,
                       "garbled": True}
                R["hostile"].append(rec)
                cur = rec
            continue
        if tag == "component" or "took a long time" in m:
            lm = LONG.search(m)
            if lm:
                R["long_loop"].append({"t": e.t, "who": lm.group(1), "ms": int(lm.group(2)), "max": int(lm.group(3))})
            continue
        if tag == "rf_bridge":
            om, rm = OKR.match(m), REJ.match(m)
            if om:
                rid = om.group(1)
                rec = open_valid.pop(rid, None)
                if rec is not None:
                    rec.update(result="ok", frames=int(om.group(2)), ms=int(om.group(3)), t_ok=e.t)
                    continue
                if cur is not None and "n" in cur and rid.startswith("f"):
                    cur["ok_ids"].append(rid)
                    cur.setdefault("ok_t", []).append(e.t)
                    continue
                ok_unclaimed.append({"t": e.t, "id": rid, "frames": int(om.group(2))})
                continue
            if rm:
                rid, code = rm.group(1), rm.group(2)
                if cur is not None and "n" in cur and "exp" in cur and "results" in cur and "ok_ids" in cur:
                    cur["results"].append((rid, code))
                    if code == "busy":
                        cur["busy_ids"].append(rid)
                    continue
                rec = open_valid.pop(rid, None)
                if rec is not None:
                    rec["result"] = code
                    continue
                if cur is not None and "case" in cur:
                    cur["results"].append((rid, code))
                    continue
                R["unparsed_results"] += 1
                continue
            if m.startswith("config: "):
                if cur is not None and "case" in cur:
                    cur["results"].append(("-", m[8:].replace("payload too large (", "too_large (").split(" ")[0]))
                    cur["cfg"] = True
                continue
            om2 = OKCONT.match(m)
            if om2 and "\n" not in m:
                pass
            continue
        if tag == "" and OKCONT.match(m):
            R["log_injection"] += 1  # fragment of a line split by a CR/LF inside a request id
    R["ok_unclaimed"] = ok_unclaimed
    R["garbled_lines"] = garbled
    # ---- verdicts
    cname = {i: c for i, c in enumerate(sc.CODES)}
    for h in R["hostile"]:
        exp = h["exp"]
        got = [c for _, c in h["results"]]
        verdict = "FAIL"
        if exp in sc.CODES and exp != "ok":
            verdict = "PASS" if got == [exp] else "FAIL"
        elif exp == "ok":
            verdict = "PASS" if (not got and not h["cfg"]) or (h["cfg"] and got == ["ok"]) else "FAIL"
        elif exp == "reject":
            verdict = "PASS" if len(got) == 1 and got[0] != "ok" else "FAIL"
        elif exp == "ok|busy":
            verdict = "PASS" if got in (["ok"], ["busy"]) else "FAIL"
        elif exp == "any":
            verdict = "INFO"
        h["got"] = got
        h["verdict"] = verdict
    for f in R["floods"]:
        exp_ok = 4 if "ok:4" in f["exp"] else 0
        if exp_ok:
            ids_ok = f["ok_ids"]
            ids_busy = f["busy_ids"]
            k = lambda s: int(s.rsplit("_", 1)[1])
            good = (len(ids_ok) == 4 and len(ids_busy) == f["n"] - 4 and sorted(map(k, ids_ok)) == [0, 1, 2, 3]
                    and sorted(map(k, ids_busy)) == list(range(4, f["n"])) and len(set(ids_ok + ids_busy)) == f["n"]
                    and ids_ok == sorted(ids_ok, key=k))
            f["verdict"] = "PASS" if good else "FAIL"
        else:
            f["verdict"] = "PASS" if len(f["results"]) == f["n"] and all(c == "unknown_protocol" for _, c in f["results"]) else "FAIL"
    for v in R["valid"]:
        v["verdict"] = "FAIL"
        if v["result"] == "ok" and v["payload"]:
            ef = expected_frames(v["payload"])
            v["expected_frames"] = ef[0] if ef else None
            v["verdict"] = "PASS" if ef and ef[0] == v["frames"] else "FAIL"
        elif v["result"] is None:
            v["verdict"] = "PENDING"
    return R


def trend(rows, key, skip=3):
    """least squares slope of key per hour over the status rows (skipping the first few minutes)."""
    pts = [(r["t"], r[key]) for r in rows[skip:] if key in r]
    if len(pts) < 5:
        return None
    n = len(pts)
    mt = sum(p[0] for p in pts) / n
    mv = sum(p[1] for p in pts) / n
    den = sum((p[0] - mt) ** 2 for p in pts)
    return (sum((p[0] - mt) * (p[1] - mv) for p in pts) / den) * 3600 if den else 0.0


def summary(R):
    S = {}
    S["boots"] = len(R["boots"])
    S["boot_lines"] = [b["line"] for b in R["boots"]]
    st = R["status"]
    resets = 0
    for a, b in zip(st, st[1:]):
        if b.get("up", 0) < a.get("up", 0):
            resets += 1
    S["uptime_regressions"] = resets
    if st:
        S["status_lines"] = len(st)
        S["heap_min"] = min(r["min"] for r in st if "min" in r)
        S["heap_last"] = st[-1].get("heap")
        S["blk_min"] = min(r["blk"] for r in st if "blk" in r)
        S["heap_slope_per_h"] = trend(st, "heap")
        S["blk_slope_per_h"] = trend(st, "blk")
        S["last_status"] = st[-1]
    from collections import Counter
    hc = Counter(h["verdict"] for h in R["hostile"])
    S["hostile"] = dict(hc)
    S["hostile_total"] = len(R["hostile"])
    S["hostile_distinct_cases"] = len({h["case"] for h in R["hostile"]})
    S["floods"] = dict(Counter(f["verdict"] for f in R["floods"]))
    S["valid"] = dict(Counter(v["verdict"] for v in R["valid"]))
    S["long_loop"] = {}
    if R["long_loop"]:
        ms = [x["ms"] for x in R["long_loop"]]
        S["long_loop"] = {"count": len(ms), "min_ms": min(ms), "max_ms": max(ms), "who": sorted({x["who"] for x in R["long_loop"]})}
    S["log_injection_fragments"] = R["log_injection"]
    S["garbled_inj_lines"] = R["garbled_lines"]
    S["ok_unclaimed"] = len(R["ok_unclaimed"])
    S["unparsed_results"] = R["unparsed_results"]
    return S


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("logs", nargs="+")
    ap.add_argument("--since")
    ap.add_argument("--until")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--details", action="store_true", help="list every failing / informational case")
    a = ap.parse_args()
    f = lambda s: ts(s + ".000") if s else None
    R = analyze(read_events(a.logs, f(a.since), f(a.until)))
    S = summary(R)
    if a.json:
        print(json.dumps({"summary": S}, indent=1, default=str))
        return
    for k, v in S.items():
        if k not in ("boot_lines", "last_status"):
            print("%-24s %s" % (k, v))
    for b in S["boot_lines"][-5:]:
        print("  boot:", b)
    if a.details:
        for h in R["hostile"]:
            if h["verdict"] != "PASS":
                print("hostile %-4s case %3d exp=%-16s got=%-24s %s" % (h["verdict"], h["case"], h["exp"], h["got"], h["note"][:50]))
        for v in R["valid"]:
            if v["verdict"] not in ("PASS",):
                print("valid", v["verdict"], v["seq"], v["result"], v.get("frames"), v.get("expected_frames"))
        for fl in R["floods"]:
            print("flood", fl["verdict"], fl["seq"], "ok:", len(fl["ok_ids"]), "busy:", len(fl["busy_ids"]))


if __name__ == "__main__":
    main()
