#!/usr/bin/env python3
"""Spike: measure OOK pulse timing from an rtl_sdr cu8 capture (numpy). Usage: measure_pulses.py cap.cu8 RATE [T_us]
Reports, per burst of frames, rising-edge-to-rising-edge bit periods (3T, unbiased by threshold) and
frame periods (72T) vs nominal, with mean/std/min/max, plus raw high/low widths."""
import sys, numpy as np
fn, rate = sys.argv[1], float(sys.argv[2]); T = float(sys.argv[3]) if len(sys.argv) > 3 else 337.0
x = np.fromfile(fn, np.uint8).astype(np.float32) - 127.5
m = np.hypot(x[0::2], x[1::2]); del x
w = max(1, int(rate / 1e6 * 8)); m = np.convolve(m, np.ones(w) / w, "same")
noise = np.median(m); peak = np.percentile(m, 99.99)
thr = (noise + peak) / 2; print(f"noise {noise:.1f} peak {peak:.1f} thr {thr:.1f}")
b = (m > thr).astype(np.int8); d = np.diff(b); rise = np.where(d == 1)[0] + 1; fall = np.where(d == -1)[0] + 1
us = 1e6 / rate
# group edges into frames: frame separated by gaps > 5 ms between consecutive rising edges
gaps = np.diff(rise) * us
starts = np.concatenate([[0], np.where(gaps > 5000)[0] + 1])  # indices into rise of frame starts (sync pulse)
# sync pulse of each frame = a rise followed by a fall of ~T and the preceding gap>5ms
frames = []
for i, s in enumerate(starts):
    e = starts[i + 1] if i + 1 < len(starts) else len(rise)
    r = rise[s:e]
    if len(r) == 13:  # sync + 12 bits (each bit has one rising edge in its high part)
        frames.append(r)
print(f"{len(frames)} complete 12-bit frames (13 rising edges)")
fp = np.array([(frames[i + 1][0] - frames[i][0]) * us for i in range(len(frames) - 1) if (frames[i + 1][0] - frames[i][0]) * us < 40000])
bp = np.concatenate([np.diff(f)[1:] * us for f in frames]) if frames else np.array([])
def st(name, a, nom):
    if len(a): print(f"{name:34s} n={len(a):5d} nominal {nom:8.1f}  mean {a.mean():8.1f}  std {a.std():6.1f}  min {a.min():8.1f}  max {a.max():8.1f}  mean err {100*(a.mean()-nom)/nom:+.2f}%")
st("frame period (rise->rise)", fp, 72 * T)
# high/low widths
hw = []; lw = []
for f in frames:
    for r in f:
        j = np.searchsorted(fall, r)
        if j < len(fall): hw.append((fall[j] - r) * us)
hw = np.array(hw)
for nom in (T, 2 * T):
    sel = hw[(hw > nom * 0.7) & (hw < nom * 1.3)]
    st(f"high width ~{nom:.0f}", sel, nom)
# time-ordered first gaps -> burst start times
bt = rise[starts] / rate
bursts = [[bt[0], 1]]
for t in bt[1:]:
    if t - bursts[-1][0] - 0 > 0 and t - (bursts[-1][0]) < 0.1 + bursts[-1][1] * 0.0245: bursts[-1][1] += 1
    else: bursts.append([t, 1])
print("bursts (start s, frames):", [(round(a, 2), n) for a, n in bursts])
