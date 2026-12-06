#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Periodic RTL-SDR verifier for the soak: every --interval seconds capture --seconds of air (decoded on the fly, no IQ
file is stored), compare the decoded frames with the requests the board reported in its serial log (txcheck.py) and append
one line to <dir>/decode_checks.csv.  Run it detached (see soak.sh).  Stdlib + numpy; needs rtl_sdr.

  soak_verify.py --dir ~/soak [--interval 900] [--seconds 60] [--first-delay 60] [--once]"""
import argparse
import csv
import os
import signal
import sys
import time
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import sdr_capture  # noqa: E402
import txcheck  # noqa: E402

COLS = ["time", "seconds", "expected", "matched", "missing", "unexpected", "bad_bursts", "frames_decoded", "pass",
        "lucci_fo_khz", "rts_fo_khz", "separation_khz", "lucci_period_err_pct", "rts_period_err_pct", "detail"]


def one_check(d, seconds):
    tmp = os.path.join(d, "tmp")
    os.makedirs(tmp, exist_ok=True)
    fn = os.path.join(tmp, "frames.jsonl")
    row = {c: "" for c in COLS}
    row["time"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    row["seconds"] = seconds
    try:
        sdr_capture.capture(seconds, fn)
        logs = [p for p in (os.path.join(d, "log", "serial.log.1"), os.path.join(d, "log", "serial.log")) if os.path.exists(p)]
        o = txcheck.run(fn, logs)
        row.update(expected=o["expected_in_window"], matched=o["matched"], missing=len(o["missing"]),
                   unexpected=len(o["unexpected_bursts"]), bad_bursts=len(o["problem_bursts"]),
                   frames_decoded=sum(b["frames_decoded"] for b in o["bursts"]), **{"pass": int(o["pass"])})
        fo = o["carrier_fo_khz"]
        row["lucci_fo_khz"] = fo.get("lucci", [""])[0]
        row["rts_fo_khz"] = fo.get("rts", [""])[0]
        row["separation_khz"] = o.get("carrier_separation_khz", "")
        for t in o["timing"]:
            if "frame period" in t["name"]:
                row["lucci_period_err_pct" if "lucci" in t["name"] else "rts_period_err_pct"] = t["err_pct"]
        det = []
        if o["missing"]:
            det.append("missing " + ",".join(o["missing"]))
        for u in o["unexpected_bursts"]:
            det.append("unexpected %s x%d" % (u["proto"], u["frames"]))
        for b in o["problem_bursts"][:3]:
            det.append("%s: %s" % (b["src"], "/".join(b["problems"])))
        if o.get("unverified_bursts"):
            det.append("%d burst(s) not content-checked (request line lost on the serial link)" % o["unverified_bursts"])
        if not o["matched"] and not o["expected_in_window"]:
            det.append("no request in window")
        row["detail"] = "; ".join(det)[:300]
        if not o["matched"] and not o.get("unverified_bursts"):
            row["pass"] = 0
    except Exception as e:  # keep the verifier alive whatever happens
        row["pass"] = 0
        row["detail"] = ("error: %s" % e)[:300]
    finally:
        try:
            os.remove(fn)
        except OSError:
            pass
    return row


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dir", required=True)
    ap.add_argument("--interval", type=float, default=900)
    ap.add_argument("--seconds", type=float, default=60)
    ap.add_argument("--first-delay", type=float, default=60)
    ap.add_argument("--once", action="store_true")
    a = ap.parse_args()
    stop = []
    signal.signal(signal.SIGTERM, lambda *_: stop.append(1))
    signal.signal(signal.SIGINT, lambda *_: stop.append(1))
    csvp = os.path.join(a.dir, "decode_checks.csv")
    new = not os.path.exists(csvp)
    nxt = time.time() + (0 if a.once else a.first_delay)
    while not stop:
        if time.time() >= nxt:
            row = one_check(a.dir, a.seconds)
            with open(csvp, "a", newline="") as f:
                w = csv.DictWriter(f, COLS)
                if new:
                    w.writeheader()
                    new = False
                w.writerow(row)
            nxt = time.time() + a.interval
            if a.once:
                print(row)
                return
        time.sleep(1)


if __name__ == "__main__":
    main()
