#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Verify an SDR capture (sdr_capture.py) against the serial log (serial_log.py) of the self-test firmware.

  txcheck.py frames.jsonl SERIAL.log [SERIAL.log.1 ...] [--json out.json] [--tol 5]

For every request the board reported as sent (`tx <id>: ok, N frames`) that lies fully inside the capture, finds the
burst on air and checks: decoded content equals the requested parameters, the frame count equals the request
(repeats + releases), RTS preamble structure (wakeup + 2 hardware syncs, then 7), the board's own frame count; then
measures timing against the golden-vector nominal values (tools/gen_vectors.py encoders) and the carrier frequency
of each protocol.  Exit status 0 if everything passed.  Stdlib only."""
import argparse
import json
import os
import statistics
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, ".."))
import analyze_log as al  # noqa: E402
import gen_vectors as gv  # noqa: E402
import selftest_cases as sc  # noqa: E402

CH_OFF = {"lucci": 433.98e6, "rts": 433.42e6}


def load(path):
    meta, frames = None, []
    with open(path) as f:
        for line in f:
            o = json.loads(line)
            if "meta" in o:
                meta = o["meta"]
            else:
                frames.append(o)
    return meta, frames


def bursts(frames, gap_s=0.4):
    out = []
    for ch in ("lucci", "rts"):
        fs = sorted((f for f in frames if f["ch"] == ch), key=lambda f: f["t"])
        cur = []
        for f in fs:
            if cur and f["t"] - cur[-1]["t_end"] > gap_s:
                out.append(cur)
                cur = []
            cur.append(f)
        if cur:
            out.append(cur)
    out.sort(key=lambda b: b[0]["t"])
    return out


def expected_requests(R):
    """Requests the board accepted and finished: [{t_start, t_end, proto, params, board_frames, src}]."""
    cases = sc.build()
    exp = []
    for v in R["valid"]:
        if v["result"] == "ok" and v["payload"]:
            exp.append({"t_start": v["t"], "t_end": v["t_ok"], "proto": v["payload"]["proto"], "params": v["payload"]["params"],
                        "board_frames": v["frames"], "src": "V%d" % v["seq"]})
    hs = R["hostile"]
    for u in R["ok_unclaimed"]:
        cand = [h for h in hs if 0 <= u["t"] - h["t"] < 4]
        if not cand:
            continue
        h = cand[-1]
        try:
            pl = json.loads(cases[h["case"]][2].decode("utf-8", "replace"))
            exp.append({"t_start": h["t"], "t_end": u["t"], "proto": pl["proto"], "params": pl["params"], "board_frames": u["frames"],
                        "src": "H%d" % h["case"]})
        except Exception:
            pass
    for f in R["floods"]:
        if f.get("ok_ids") and f.get("ok_t"):
            exp.append({"t_start": f["t"], "t_end": max(f["ok_t"]), "proto": "lucci_213280",
                        "params": {"remote_id": "0xFFFF", "button": "POWER", "repeats": len(f["ok_ids"])},
                        "board_frames": len(f["ok_ids"]), "src": "F%d" % f["seq"]})
    exp.sort(key=lambda e: e["t_end"])
    return exp


def burst_key(b):
    for f in b:
        if f.get("proto"):
            return f["proto"]
    return None


def expected_key(e):
    return e["proto"]


def frame_matches(proto, params, fr):
    """(kind, ok) of one decoded frame against the request: kind in btn / rel / other."""
    meta, _ = gv.ENCODERS[proto](params)
    f = fr["fields"]
    if proto == "lucci_uc7216t":
        want = format(int(meta["frame_bytes"], 16), "012b")
        rel = format(int(meta["release_frame_bytes"], 16), "012b")
        if fr["proto"] != proto:
            return "other"
        return "btn" if f["bits"] == want else "rel" if f["bits"] == rel else "other"
    if proto == "lucci_213280":
        want = format(int(meta["frame_bytes"], 16), "024b")
        return "btn" if fr["proto"] == proto and f["bits"] == want else "other"
    if fr["proto"] != "somfy_rts":
        return "other"
    return "btn" if f.get("raw") == meta["frame_bytes"] and f.get("checksum_ok") else "other"


def check_burst(e, b, tol):
    proto, params = e["proto"], e["params"]
    meta, frames = gv.ENCODERS[proto](params)
    n_exp = len(frames)
    kinds = [frame_matches(proto, params, f) for f in b]
    res = {"src": e["src"], "proto": proto, "frames_expected": n_exp, "frames_decoded": len(b), "board_frames": e["board_frames"],
           "btn": kinds.count("btn"), "rel": kinds.count("rel"), "other": kinds.count("other"), "problems": []}
    if proto == "lucci_uc7216t":
        if res["btn"] != meta["repeats"] or res["rel"] != meta["releases"] or res["other"]:
            res["problems"].append("uc7216t frames btn/rel/other = %d/%d/%d, expected %d/%d/0" % (res["btn"], res["rel"], res["other"], meta["repeats"], meta["releases"]))
    elif proto == "lucci_213280":
        if res["btn"] != meta["repeats"] or res["other"]:
            res["problems"].append("213280 frames ok/other = %d/%d, expected %d/0" % (res["btn"], res["other"], meta["repeats"]))
    else:
        if res["btn"] != n_exp or res["other"]:
            res["problems"].append("rts frames ok/other = %d/%d, expected %d/0" % (res["btn"], res["other"], n_exp))
        for i, f in enumerate(b):
            fl = f["fields"]
            want_hw, want_wake = (2, True) if i == 0 else (7, False)
            if fl.get("hwsync") != want_hw or bool(fl.get("wakeup")) != want_wake:
                res["problems"].append("rts frame %d preamble hwsync=%s wakeup=%s, expected %d/%s" % (i, fl.get("hwsync"), fl.get("wakeup"), want_hw, want_wake))
                break
        if b and b[0]["fields"].get("raw"):
            fl = b[0]["fields"]
            if (fl["address"].lower() != "0x%06x" % int(params["address"], 16) or fl["counter"] != params["counter"]
                    or fl["cmd"] != gv.RTS_COMMANDS[params["command"]]):
                res["problems"].append("rts fields %s differ from the request" % fl["raw"])
    if e["board_frames"] != n_exp:
        res["problems"].append("board reported %s frames, encoder predicts %d" % (e["board_frames"], n_exp))
    if len(b) != n_exp:
        res["problems"].append("%d frames on air, expected %d" % (len(b), n_exp))
    fos = [f["fo_hz"] for f in b if f.get("fo_hz") is not None and f.get("ok")]
    res["carrier_hz"] = (CH_OFF[b[0]["ch"]] + statistics.mean(fos)) if False else None
    res["fo_hz"] = statistics.mean(fos) if fos else None
    res["ch"] = b[0]["ch"]
    return res


class Stat:
    def __init__(self, name, nominal):
        self.name, self.nom, self.v = name, nominal, []

    def add(self, x):
        self.v.append(x)

    def row(self, tol):
        if not self.v:
            return None
        m = statistics.mean(self.v)
        err = 100 * (m - self.nom) / self.nom
        med = statistics.median(self.v)
        return {"name": self.name, "n": len(self.v), "nominal": round(self.nom, 1), "mean": round(m, 1),
                "median": round(med, 1), "n_over_2pct": sum(1 for x in self.v if x > med * 1.02),
                "std": round(statistics.pstdev(self.v), 1), "min": round(min(self.v), 1), "max": round(max(self.v), 1),
                "err_pct": round(err, 2), "pass": abs(err) <= tol}


def timing(pairs, tol):
    """pairs: [(expected request, burst)] for matched bursts. Returns stat rows per protocol."""
    S = {}

    def st(key, name, nom):
        if key not in S:
            S[key] = Stat(name, nom)
        return S[key]

    for e, b in pairs:
        proto = e["proto"]
        meta, frames = gv.ENCODERS[proto](e["params"])
        good = [f for f in b if f.get("ok")]
        if proto.startswith("lucci"):
            unit = gv.UC_T if proto == "lucci_uc7216t" else gv.T213_T
            frame_us = sum(abs(p) for p in frames[0])
            nb = 12 if proto == "lucci_uc7216t" else 24
            for a, c in zip(b, b[1:]):
                if a.get("ok") and c.get("ok"):
                    st((proto, "period"), "%s frame period (rise->rise)" % proto, frame_us).add((c["t"] - a["t"]) * 1e6)
            for f in good:
                r = f["runs"]  # [level, us]
                if len(r) <= 2 * nb:  # decoder flagged it ok but too few runs to measure (content is checked elsewhere)
                    continue
                st((proto, "T"), "%s unit T from bit cells/3" % proto, unit).add(
                    statistics.mean((r[1 + 2 * i][1] + r[2 + 2 * i][1]) / 3 for i in range(nb)))
                for i in range(nb):
                    st((proto, "cell"), "%s bit cell low+high (3T)" % proto, 3 * unit).add(r[1 + 2 * i][1] + r[2 + 2 * i][1])
                st((proto, "sync"), "%s sync high (T)" % proto, unit).add(r[0][1])
                for i in range(nb):
                    for lv, d in (r[1 + 2 * i], r[2 + 2 * i]):
                        for mult in (1, 2):
                            if abs(d - mult * unit) < 0.35 * unit:
                                st((proto, lv, mult), "%s %s width %dT" % (proto, "high" if lv else "low", mult), mult * unit).add(d)
        else:
            sw = []
            for fr in frames:
                off = 0
                for p in fr:
                    if p == gv.RTS_SWSYNC_HIGH:
                        break
                    off += abs(p)
                sw.append((off, sum(abs(p) for p in fr)))
            for i, (a, c) in enumerate(zip(b, b[1:])):
                if a.get("ok") and c.get("ok") and i + 1 < len(sw):
                    nom = (sw[i][1] - sw[i][0]) + sw[i + 1][0]
                    st(("rts", "period"), "somfy_rts frame period (sync rise->rise)", nom).add((c["fields"]["sync_t"] - a["fields"]["sync_t"]) * 1e6)
            for f in good:
                r = f["runs"]
                k = next((i for i, (lv, d) in enumerate(r) if lv == 1 and 3600 <= d <= 6000), None)
                for i, (lv, d) in enumerate(r[:k] if k is not None else []):
                    if 1750 <= d <= 3250:
                        st(("rts", lv, 2500), "somfy_rts hardware sync %s (2500)" % ("high" if lv else "low"), 2500).add(d)
                if k is not None:
                    st(("rts", "swsync"), "somfy_rts software sync high (4800)", 4800).add(r[k][1])
                    for lv, d in r[k + 1:-1]:
                        for mult in (1, 2):
                            if abs(d - mult * 640) < 200:
                                st(("rts", lv, mult), "somfy_rts data %s %d us" % ("high" if lv else "low", 640 * mult), 640 * mult).add(d)
                st(("rts", "half"), "somfy_rts half-bit estimate", 640).add(f["fields"]["half_us"])
    return [r for r in (s.row(tol) for _, s in sorted(S.items(), key=lambda kv: str(kv[0]))) if r]


def match(exp, brs, meta, window=1.5):
    """Align bursts to requests by content and time; returns (pairs, missing, unexpected, offset)."""
    t0, dur = meta["t0"], meta["seconds"]
    inwin = [e for e in exp if e["t_start"] > t0 + 0.5 and e["t_end"] < t0 + dur - 0.5]
    best = None
    for e in inwin[:12]:
        for b in brs:
            if burst_key(b) != expected_key(e):
                continue
            off = e["t_end"] - (t0 + b[-1]["t_end"])
            n = 0
            for e2 in inwin:
                for b2 in brs:
                    if burst_key(b2) == expected_key(e2) and abs(e2["t_end"] - (t0 + b2[-1]["t_end"]) - off) < window:
                        n += 1
                        break
            if best is None or n > best[0]:
                best = (n, off)
    off = best[1] if best else 0.0
    pairs, used, missing = [], set(), []
    for e in inwin:
        cand = [(abs(e["t_end"] - (t0 + b[-1]["t_end"]) - off), i) for i, b in enumerate(brs)
                if i not in used and burst_key(b) == expected_key(e)]
        cand = [c for c in cand if c[0] < window]
        if cand:
            i = min(cand)[1]
            used.add(i)
            pairs.append((e, brs[i]))
        else:
            missing.append(e)
    unexpected = [b for i, b in enumerate(brs) if i not in used and b[0]["t"] > 0.5 and b[-1]["t_end"] < dur - 0.5]
    return pairs, missing, unexpected, off, len(inwin)


def run(frames_path, logs, tol=5.0):
    meta, frames = load(frames_path)
    R = al.analyze(al.read_events(logs, meta["t0"] - 5, meta["t0"] + meta["seconds"] + 30))
    exp = expected_requests(R)
    brs = bursts(frames)
    pairs, missing, unexpected, off, n_in = match(exp, brs, meta)
    results = [check_burst(e, b, tol) for e, b in pairs]
    # a burst whose request line was lost to serial corruption but whose "tx <id>: ok" result is in the log within 3 s is
    # reported as unverified instead of unexpected (the content cannot be checked, but the board did transmit it)
    unverified = []
    claims = [dict(c) for c in R.get("ok_unclaimed", [])]
    keep = []
    for b in unexpected:
        tb = meta["t0"] + b[-1]["t_end"] + off
        hit = next((c for c in claims if abs(c["t"] - tb) < 3.0 and not c.get("used")), None)
        if hit:
            hit["used"] = True
            unverified.append(b)
        else:
            keep.append(b)
    unexpected = keep
    out = {"meta": meta, "expected_in_window": n_in, "matched": len(pairs), "missing": [m["src"] for m in missing],
           "unverified_bursts": len(unverified),
           "unexpected_bursts": [{"proto": burst_key(b), "frames": len(b), "t": round(b[0]["t"], 2), "wall": round(meta["t0"] + b[0]["t"], 2),
                                 "note": b[0].get("note"), "fields": b[0].get("fields")} for b in unexpected],
           "clock_offset_s": round(off, 3), "bursts": results, "timing": timing(pairs, tol)}
    fo = {}
    for r in results:
        if r["fo_hz"] is not None:
            fo.setdefault(r["ch"], []).append(r["fo_hz"])
    out["carrier_fo_khz"] = {k: [round(statistics.mean(v) / 1e3, 3), round(statistics.pstdev(v) / 1e3, 3), len(v)] for k, v in fo.items()}
    if len(fo) == 2:
        sep = 433.98e6 + statistics.mean(fo["lucci"]) - (433.42e6 + statistics.mean(fo["rts"]))
        out["carrier_separation_khz"] = round(sep / 1e3, 3)
    seq = [r["ch"] for r in results]
    out["retunes_rts_to_lucci"] = sum(1 for a, b in zip(seq, seq[1:]) if a == "rts" and b == "lucci")
    out["retunes_lucci_to_rts"] = sum(1 for a, b in zip(seq, seq[1:]) if a == "lucci" and b == "rts")
    prob = [r for r in results if r["problems"]]
    out["problem_bursts"] = prob
    out["pass"] = not prob and not missing and not unexpected and bool(pairs or unverified)
    return out


def report(o, tol):
    m = o["meta"]
    print("capture %.1f s, expected requests in window %d, matched %d, missing %s, unexpected bursts %s, clock offset %.3f s" % (
        m["seconds"], o["expected_in_window"], o["matched"], o["missing"], o["unexpected_bursts"], o["clock_offset_s"]))
    by = {}
    for r in o["bursts"]:
        d = by.setdefault(r["proto"], [0, 0, 0])
        d[0] += 1
        d[1] += 0 if r["problems"] else 1
        d[2] += r["frames_decoded"]
    for p, (n, ok, fr) in sorted(by.items()):
        print("  %-14s bursts %3d   fully correct %3d   frames decoded %5d" % (p, n, ok, fr))
    for r in o["problem_bursts"][:10]:
        print("  PROBLEM", r["src"], r["proto"], "; ".join(r["problems"]))
    print("carrier offset from nominal (kHz, mean/std/n):", o["carrier_fo_khz"], " separation lucci-rts (kHz):", o.get("carrier_separation_khz"))
    print("consecutive correct bursts RTS->Lucci: %d, Lucci->RTS: %d (each needs a carrier retune)" % (o["retunes_rts_to_lucci"], o["retunes_lucci_to_rts"]))
    print("%-52s %5s %9s %9s %9s %7s %8s %8s %7s %s" % ("timing (us)", "n", "nominal", "mean", "median", "std", "min", "max", "err%", "n>med+2%"))
    for r in o["timing"]:
        print("%-52s %5d %9.1f %9.1f %9.1f %7.1f %8.1f %8.1f %+7.2f %4d %s" % (r["name"], r["n"], r["nominal"], r["mean"], r["median"], r["std"],
                                                                         r["min"], r["max"], r["err_pct"], r["n_over_2pct"],
                                                                         "" if r["pass"] else "<-- outside +/-%g%%" % tol))
    print("RESULT:", "PASS" if o["pass"] else "FAIL")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("frames")
    ap.add_argument("logs", nargs="+")
    ap.add_argument("--json")
    ap.add_argument("--tol", type=float, default=5.0)
    a = ap.parse_args()
    o = run(a.frames, a.logs, a.tol)
    report(o, a.tol)
    if a.json:
        with open(a.json, "w") as f:
            json.dump(o, f, indent=1)
    sys.exit(0 if o["pass"] else 1)


if __name__ == "__main__":
    main()
