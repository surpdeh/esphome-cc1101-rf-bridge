#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Summary of a running (or finished) soak: uptime, reboots and reset reasons, heap trend, result counts by code, decode pass rate
from the SDR checks, last warnings and errors.   soak_report.py --dir <soak dir> [--last 15] [--json]
Reads <dir>/log/serial.log[.N], <dir>/log/events.log, <dir>/decode_checks.csv, <dir>/started.  Stdlib only."""
import argparse
import csv
import glob
import json
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import analyze_log as al  # noqa: E402


def logs_oldest_first(base):
    rot = sorted(glob.glob(base + ".[0-9]*"), key=lambda p: -int(p.rsplit(".", 1)[1]))
    return rot + ([base] if os.path.exists(base) else [])


def fmt_dur(s):
    s = int(s)
    return "%dd %02dh %02dm" % (s // 86400, s % 86400 // 3600, s % 3600 // 60)


def du(path):
    return sum(os.path.getsize(os.path.join(r, f)) for r, _, fs in os.walk(path) for f in fs)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dir", required=True)
    ap.add_argument("--last", type=int, default=15, help="how many recent warning/error lines to show")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    out = {}
    started = None
    try:
        started = int(open(os.path.join(a.dir, "started")).read().strip())
    except (OSError, ValueError):
        pass
    now = time.time()
    if started:
        out["monitoring_for"] = fmt_dur(now - started)
    paths = logs_oldest_first(os.path.join(a.dir, "log", "serial.log"))
    if not paths:
        print("no serial log yet")
        return 1
    evs = al.read_events(paths)
    R = al.analyze(evs)
    S = al.summary(R)
    st = R["status"]
    out["log_span"] = "%s .. %s" % (time.strftime("%F %T", time.localtime(evs[0].t)), time.strftime("%F %T", time.localtime(evs[-1].t)))
    out["log_age_s"] = round(now - evs[-1].t, 1)
    if st:
        out["board_uptime"] = fmt_dur(st[-1]["up"])
        out["board_uptime_s"] = st[-1]["up"]
    boots = R["boots"]
    out["boot_lines_seen"] = len(boots)
    out["reboots_while_monitored"] = max(0, len(boots) - 1)
    out["uptime_regressions"] = S["uptime_regressions"]
    out["reset_reasons"] = sorted({re.search(r"reset='([^']*)'", b["line"]).group(1) for b in boots if "reset=" in b["line"]})
    out["boot_lines"] = S["boot_lines"][-5:]
    fatal = [e.raw for e in evs if re.search(r"Soft WDT|Hardware WDT|Exception \(|rst cause|abort|panic|stack smashing|Fatal exception", e.raw, re.I)]
    out["crash_or_wdt_lines"] = len(fatal)
    if st:
        out["heap_free_last"] = S["heap_last"]
        out["heap_free_min"] = S["heap_min"]
        out["heap_largest_block_min"] = S["blk_min"]
        out["heap_slope_bytes_per_hour"] = None if S.get("heap_slope_per_h") is None else round(S["heap_slope_per_h"], 1)
        out["block_slope_bytes_per_hour"] = None if S.get("blk_slope_per_h") is None else round(S["blk_slope_per_h"], 1)
        last = st[-1]
        out["board_counters_since_boot"] = {k: last[k] for k in ("ok", "bp", "uproto", "ubtn", "oor", "busy", "big", "uns", "cfg_ok", "cfg_err", "mism", "stall", "sta") if k in last}
    out["valid_requests"] = S["valid"]
    out["hostile_verdicts"] = S["hostile"]
    out["hostile_total"] = S["hostile_total"]
    out["flood_verdicts"] = S["floods"]
    out["long_loop_warnings"] = S["long_loop"]
    out["log_injection_fragments"] = S["log_injection_fragments"]
    # result counts by code, as logged (all boots)
    codes = {}
    for e in evs:
        m = al.REJ.match(e.msg) if e.tag == "rf_bridge" else None
        if m:
            codes[m.group(2)] = codes.get(m.group(2), 0) + 1
        elif e.tag == "rf_bridge" and al.OKR.match(e.msg):
            codes["ok"] = codes.get("ok", 0) + 1
    out["tx_results_by_code"] = dict(sorted(codes.items()))
    # SDR checks
    csvp = os.path.join(a.dir, "decode_checks.csv")
    rows = []
    if os.path.exists(csvp):
        with open(csvp, newline="") as f:
            rows = list(csv.DictReader(f))
    if rows:
        done = [r for r in rows if r["expected"] not in ("", "0")]
        passed = [r for r in rows if r["pass"] in ("1", "True", "PASS", "true")]
        exp = sum(int(r["expected"] or 0) for r in rows)
        mat = sum(int(r["matched"] or 0) for r in rows)
        out["sdr_checks"] = {"checks": len(rows), "passed": len(passed), "with_requests_in_window": len(done),
                             "requests_expected": exp, "requests_matched": mat,
                             "unexpected_bursts": sum(int(r["unexpected"] or 0) for r in rows),
                             "last": rows[-1]["time"] + " pass=" + rows[-1]["pass"] + " " + rows[-1].get("detail", "")[:80]}
    else:
        out["sdr_checks"] = "none yet (first check about a minute after start, then every interval)"
    # last warnings / errors from the long-lived events file
    ev = []
    for p in logs_oldest_first(os.path.join(a.dir, "log", "events.log")):
        with open(p, errors="replace") as f:
            for line in f:
                if re.search(r"\]\[[EW]\]\[|WDT|xception|PLANNED|serial_log", line) and "tx/result not published" not in line and \
                        not re.search(r"rf_bridge:\d+\]: (tx .*: rejected|config: )", line):
                    ev.append(line.rstrip())
    out["last_warnings"] = ev[-a.last:]
    out["disk_bytes_logs"] = du(os.path.join(a.dir, "log"))
    out["disk_bytes_total"] = du(a.dir)
    if a.json:
        print(json.dumps(out, indent=1, default=str))
        return 0
    for k, v in out.items():
        if k == "last_warnings":
            print("last warnings/errors (events.log; rejected requests excluded):")
            for l in v:
                print("   ", l[:200])
        elif k == "boot_lines":
            for l in v:
                print("  boot:", l)
        else:
            print("%-28s %s" % (k, v))
    return 0


if __name__ == "__main__":
    sys.exit(main())
