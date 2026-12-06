#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Capture the RTL-SDR for N seconds, decode on the fly (rfdecode.py) and write the frames as JSON lines.
Nothing is stored on disk except the (small) decoded frames: no IQ file.  Needs `rtl_sdr` on the PATH.

  sdr_capture.py --seconds 60 --out frames.jsonl [--gain 30] [--center 433.70e6] [--rate 1024000] [--device 0]

First line: {"meta": {"t0": <wall epoch s of sample 0, estimated>, "rate":..., "center":..., "seconds":...}}.
Then one object per decoded frame: Frame.to_dict(runs=True) with `t` / `t_end` in seconds since sample 0.
The SDR is tuned between the two carriers (Lucci 433.98, RTS 433.42: +/-280 kHz) so one capture sees both."""
import argparse
import json
import subprocess
import sys
import time
import os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rfdecode import Decoder  # noqa: E402


def capture(seconds, out, center=433.70e6, rate=1024000, gain=30, device=0, rtl_sdr="rtl_sdr"):
    n = int(rate * seconds)
    # no `-n`: one rtl_sdr build was seen to ignore it for large counts; we stop it ourselves after n samples
    cmd = [rtl_sdr, "-d", str(device), "-f", str(int(center)), "-s", str(int(rate))]
    if gain:
        cmd += ["-g", str(gain)]
    cmd.append("-")
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    dec = Decoder(rate, center)
    frames, t0 = [], None
    total = 0
    while True:
        want = n * 2 - total
        if want <= 0:
            break
        buf = p.stdout.read(min(1 << 19, want))
        if not buf:
            break
        if t0 is None:
            t0 = time.time() - len(buf) / 2 / rate
        total += len(buf)
        frames += dec.feed(buf)
    frames += dec.flush()
    p.stdout.close()  # rtl_sdr blocks writing to a pipe nobody reads: SIGPIPE / terminate / kill, in that order
    p.terminate()
    try:
        p.wait(5)
    except subprocess.TimeoutExpired:
        p.kill()
        p.wait()
    if total < n * 2 * 0.9:
        raise RuntimeError("rtl_sdr delivered only %d of %d bytes (is the dongle busy?)" % (total, n * 2))
    meta = {"t0": t0, "rate": rate, "center": center, "seconds": total / 2 / rate, "gain": gain}
    with open(out, "w") as f:
        f.write(json.dumps({"meta": meta}) + "\n")
        for fr in frames:
            f.write(json.dumps(fr.to_dict(runs=True)) + "\n")
    return meta, len(frames)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seconds", type=float, default=30)
    ap.add_argument("--out", required=True)
    ap.add_argument("--gain", type=int, default=30)
    ap.add_argument("--center", type=float, default=433.70e6)
    ap.add_argument("--rate", type=int, default=1024000)
    ap.add_argument("--device", type=int, default=0)
    a = ap.parse_args()
    meta, n = capture(a.seconds, a.out, a.center, a.rate, a.gain, a.device)
    print("captured %.1f s, %d frames -> %s" % (meta["seconds"], n, a.out))


if __name__ == "__main__":
    main()
