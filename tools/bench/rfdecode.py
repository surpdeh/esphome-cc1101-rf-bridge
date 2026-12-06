#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Streaming OOK decoder for rtl_sdr cu8 IQ: finds Lucci (uc7216t 12 bit, 213280 24 bit) and RTS-compatible frames.

One capture centred between the carriers covers both (default centre 433.70 MHz, 1.024 MS/s: Lucci 433.98 = +280 kHz,
RTS 433.42 = -280 kHz). Each channel is mixed to baseband, low-passed with a 3-stage boxcar (about -50 dB at the other
carrier) and decimated by 4, the envelope is sliced with a tracked noise/peak threshold, and the run lengths are parsed.
Independent of the owner's proof-of-concept decoders (cross-checked against them once, see docs/BENCH-TESTS.md).

Library:  Decoder(rate, center_hz).feed(bytes) -> [Frame]       Frame.to_dict()
CLI:      rfdecode.py capture.cu8 [--runs] | rtl_sdr -f 433700000 -s 1024000 - | rfdecode.py -
numpy only."""
import argparse
import json
import sys

import numpy as np

LUCCI_HZ, RTS_HZ = 433.98e6, 433.42e6
GLITCH_US = 30.0


class Frame:
    __slots__ = ("proto", "ch", "t", "t_end", "gap_us", "fields", "runs", "peak", "fo_hz", "ok", "note")

    def __init__(self, **kw):
        for k in self.__slots__:
            setattr(self, k, kw.get(k))

    def to_dict(self, runs=False):
        d = {k: getattr(self, k) for k in self.__slots__ if k != "runs"}
        if runs:
            d["runs"] = [[lv, round(us, 1)] for lv, us in self.runs]
        return d


def descramble(raw):
    p = bytearray(raw)
    for i in range(1, 7):
        p[i] = raw[i] ^ raw[i - 1]
    return bytes(p)


def rts_fields(raw):
    p = descramble(raw)
    x = 0
    for b in p:
        x ^= (b >> 4) ^ (b & 15)
    return {"key": p[0], "cmd": p[1] >> 4, "counter": (p[2] << 8) | p[3],
            "address": "0x%06X" % (p[4] | p[5] << 8 | p[6] << 16), "checksum_ok": x == 0, "raw": raw.hex().upper()}


class Channel:
    """Demodulator of one carrier. kind: 'lucci' or 'rts'."""

    def __init__(self, kind, off_hz, rate):
        self.kind, self.off, self.rate = kind, off_hz, rate
        self.dec = 4
        self.fs = rate / self.dec
        self.us = 1e6 / self.fs  # microseconds per decimated sample
        k = np.ones(4) / 4
        self.kern = np.convolve(np.convolve(k, k), k)
        self.nraw = 0  # raw samples consumed (for the mixer phase)
        self.itail = np.zeros(len(self.kern) - 1, np.complex64)
        self.noise = None
        self.peak = 0.0
        self.pos = 0  # decimated samples consumed
        self.level = 0
        self.run_start = 0
        self.runs = []  # closed (level, start, len, S) since the last boundary
        self.gap_min = (5000 if kind == "lucci" else 20000) / self.us
        self.glitch = GLITCH_US / self.us
        self.frames = []
        self.skip_gap = False
        self.s_acc = 0j

    def feed(self, iq, n0):
        """iq: complex64 raw samples starting at raw index n0 (contiguous). Returns new frames."""
        n = np.arange(n0, n0 + len(iq))
        ph = (-2 * np.pi * self.off / self.rate) * (n % int(self.rate)) % (2 * np.pi)
        z = iq * np.exp(1j * ph).astype(np.complex64)
        z = np.concatenate([self.itail, z])
        self.itail = z[-(len(self.kern) - 1):]
        y = np.convolve(z, self.kern, mode="valid")  # len = len(z) - 9
        # decimation phase must be continuous across chunks: raw index of y[i] is n0 - 9 + i
        start = (-n0) % self.dec
        y = y[start::self.dec]
        if len(y) < 4:
            return []
        e = np.abs(y).astype(np.float32)
        self._slice(e, y)
        return self._parse()

    def _slice(self, e, y):
        dt = len(e) / self.fs
        lo = float(np.percentile(e, 20))
        hi = float(np.percentile(e, 99.9))
        if self.noise is None or lo < self.noise:
            self.noise = lo
        else:
            self.noise += (lo - self.noise) * min(1.0, dt / 5.0)
        self.peak = max(hi, self.peak * 0.5 ** (dt / 3.0))
        if self.peak < max(2.5 * self.noise, self.noise + 6):
            on = np.zeros(len(e), bool)
            hi_ok = None
        else:
            span = self.peak - self.noise
            hi_t, lo_t = self.noise + 0.55 * span, self.noise + 0.45 * span
            hi_ok = e > hi_t
            lo_ok = e < lo_t
            idx = np.maximum.accumulate(np.where(hi_ok | lo_ok, np.arange(len(e)), -1))
            on = np.where(idx >= 0, hi_ok[np.maximum(idx, 0)], bool(self.level))
        b = on.astype(np.int8)
        ch = np.flatnonzero(np.diff(np.concatenate([[self.level], b])))
        # frequency of the carrier inside each closed high run: angle of sum y[n+1]*conj(y[n])
        d = np.concatenate([y[1:] * np.conj(y[:-1]), [0]])
        cs = np.concatenate([[0], np.cumsum(d)])
        lv = self.level
        for i in ch:
            st = self.pos + int(i)
            s = 0j
            if lv == 1 and self.run_start >= self.pos:  # whole run inside this chunk
                a, bb = self.run_start - self.pos + 4, int(i) - 4
                if bb > a:
                    s = complex(cs[bb] - cs[a])
            self._close(lv, self.run_start, st - self.run_start, s)
            self.run_start = st
            lv ^= 1
        self.level = lv
        self.pos += len(e)

    def _close(self, lv, st, ln, s):
        r = self.runs
        if ln < self.glitch and r:
            p = r[-1]
            r[-1] = (p[0], p[1], p[2] + ln, p[3])
        elif r and r[-1][0] == lv:
            p = r[-1]
            r[-1] = (lv, p[1], p[2] + ln, p[3] + s)
        else:
            if lv == 0 and ln >= self.gap_min:
                self._boundary(ln)
                return
            r.append((lv, st, ln, s))

    def _boundary(self, gap_len):
        if self.runs:
            f = self._frame(self.runs, gap_len * self.us)
            if f:
                self.frames.append(f)
        self.runs = []
        self.skip_gap = False

    def _parse(self):
        # a low run in progress that is long enough closes the frame now
        if self.level == 0 and not self.skip_gap and self.pos - self.run_start >= self.gap_min and self.runs:
            self._boundary(self.pos - self.run_start)
            self.skip_gap = True
        out, self.frames = self.frames, []
        return out

    # ---- frame parsers ---------------------------------------------------------------------------------------
    def _frame(self, runs, gap_us):
        rr = [(lv, ln * self.us) for lv, st, ln, s in runs]
        if sum(d for lv, d in rr if lv) < 100:  # a runt (edge leakage from the other channel), not a frame
            return None
        t = runs[0][1] / self.fs
        t_end = (runs[-1][1] + runs[-1][2]) / self.fs
        peak = self.peak
        S = sum(r[3] for r in runs)
        fo = float(np.angle(S) * self.fs / (2 * np.pi)) if abs(S) > 0 else None
        if self.kind == "lucci":
            return self._lucci(rr, t, t_end, gap_us, peak, fo)
        return self._rts(rr, t, t_end, gap_us, peak, fo)

    def _lucci(self, rr, t, t_end, gap_us, peak, fo):
        if len(rr) % 2 != 1 or rr[0][0] != 1:
            return Frame(proto=None, ch="lucci", t=t, t_end=t_end, gap_us=gap_us, runs=rr, peak=peak, fo_hz=fo, ok=False,
                         note="bad structure: %d runs" % len(rr), fields={})
        nb = (len(rr) - 1) // 2
        pairs = [(rr[1 + 2 * i][1], rr[2 + 2 * i][1]) for i in range(nb)]
        T = float(np.median([(a + b) / 3 for a, b in pairs])) if pairs else 0
        bits, ok = [], 150 < T < 700
        for lo, hi in pairs:
            if lo < 1.5 * T and hi > 1.5 * T:
                bits.append(1)
            elif lo > 1.5 * T and hi < 1.5 * T:
                bits.append(0)
            else:
                ok = False
                bits.append(-1)
        bs = "".join("?" if b < 0 else str(b) for b in bits)
        proto = {12: "lucci_uc7216t", 24: "lucci_213280"}.get(nb)
        if proto is None:
            ok = False
        return Frame(proto=proto, ch="lucci", t=t, t_end=t_end, gap_us=gap_us, runs=rr, peak=peak, fo_hz=fo,
                     ok=ok and proto is not None, note="" if proto else "%d bits" % nb,
                     fields={"bits": bs, "nbits": nb, "T_us": round(T, 1)})

    def _rts(self, rr, t, t_end, gap_us, peak, fo):
        sync = next((i for i, (lv, d) in enumerate(rr) if lv == 1 and 3600 <= d <= 6000), None)
        if sync is None:
            return Frame(proto=None, ch="rts", t=t, t_end=t_end, gap_us=gap_us, runs=rr, peak=peak, fo_hz=fo, ok=False,
                         note="no software sync", fields={})
        ds = [d for lv, d in rr[sync + 1:]]
        lvs = [lv for lv, d in rr[sync + 1:]]
        if len(ds) < 2:
            return Frame(proto=None, ch="rts", t=t, t_end=t_end, gap_us=gap_us, runs=rr, peak=peak, fo_hz=fo, ok=False,
                         note="short", fields={})
        h = 640.0
        for _ in range(3):
            h = float(np.median([d if d < 1.5 * h else d / 2 for d in ds[:-1] if d < 2.5 * h] or [h]))
        halves = []
        need_total = 113  # sync low half + 56 bits * 2
        for d, lv in zip(ds, lvs):
            need = need_total - len(halves)
            x = d / h
            if x >= need - 0.45:
                halves += [lv] * need
                break
            if not 0.55 <= x < 2.45:
                break
            halves += [lv] * int(x + 0.5)
        if len(halves) == need_total - 1 and halves[-1] == 1:
            halves.append(0)  # the last half-bit was low: it is part of the trailing gap run
        ok = len(halves) == need_total and halves[0] == 0
        bits = []
        if ok:
            for a, b in zip(halves[1::2], halves[2::2]):
                if a == b:
                    ok = False
                    break
                bits.append(b)
        fields = {"half_us": round(h, 1)}
        if ok and len(bits) == 56:
            raw = bytes(int("".join(map(str, bits[8 * k:8 * k + 8])), 2) for k in range(7))
            fields.update(rts_fields(raw))
        else:
            ok = False
        # preamble: hardware syncs (2.5 ms high + 2.5 ms low) and wakeup
        pre = rr[:sync]
        hw = 0
        j = len(pre) - 1
        while j >= 1 and pre[j][0] == 0 and pre[j - 1][0] == 1 and 1750 <= pre[j][1] <= 3250 and 1750 <= pre[j - 1][1] <= 3250:
            hw += 1
            j -= 2
        wake = j >= 1 and pre[j][0] == 0 and 12000 <= pre[j][1] <= 24000 and pre[j - 1][0] == 1 and 7000 <= pre[j - 1][1] <= 13000
        fields.update(hwsync=hw, wakeup=bool(wake), sync_t=rr[0][1] and (t + sum(d for lv, d in rr[:sync]) / 1e6))
        return Frame(proto="somfy_rts" if ok else None, ch="rts", t=t, t_end=t_end, gap_us=gap_us, runs=rr, peak=peak,
                     fo_hz=fo, ok=ok, note="" if ok else "bad manchester", fields=fields)


class Decoder:
    def __init__(self, rate=1024000, center_hz=433.70e6, channels=("lucci", "rts"), lucci_hz=LUCCI_HZ, rts_hz=RTS_HZ):
        self.rate, self.center = rate, center_hz
        self.ch = [Channel(k, (lucci_hz if k == "lucci" else rts_hz) - center_hz, rate) for k in channels]
        self.n = 0
        self.pending = b""

    def feed(self, data):
        data = self.pending + data
        m = len(data) & ~1
        self.pending = data[m:]
        if not m:
            return []
        x = np.frombuffer(data[:m], np.uint8).astype(np.float32) - 127.5
        iq = (x[0::2] + 1j * x[1::2]).astype(np.complex64)
        out = []
        for c in self.ch:
            out += c.feed(iq, self.n)
        self.n += len(iq)
        out.sort(key=lambda f: f.t)
        return out

    @property
    def seconds(self):
        return self.n / self.rate

    def flush(self):
        """Close frames still waiting for their trailing gap (stream ended)."""
        out = []
        for c in self.ch:
            if c.runs:
                c._boundary(c.gap_min)
            out += c.frames
            c.frames = []
        return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("input")
    ap.add_argument("--rate", type=float, default=1024000)
    ap.add_argument("--center", type=float, default=433.70e6)
    ap.add_argument("--runs", action="store_true", help="include the run lengths of every frame")
    ap.add_argument("--lucci-hz", type=float, default=LUCCI_HZ, help="carrier the Lucci channel is tuned to (default 433.98e6)")
    ap.add_argument("--rts-hz", type=float, default=RTS_HZ, help="carrier the RTS channel is tuned to (default 433.42e6)")
    a = ap.parse_args()
    f = sys.stdin.buffer if a.input == "-" else open(a.input, "rb")
    d = Decoder(a.rate, a.center, lucci_hz=a.lucci_hz, rts_hz=a.rts_hz)
    while True:
        buf = f.read(1 << 19)
        if not buf:
            break
        for fr in d.feed(buf):
            print(json.dumps(fr.to_dict(a.runs)), flush=True)
    for fr in d.flush():
        print(json.dumps(fr.to_dict(a.runs)), flush=True)


if __name__ == "__main__":
    try:
        main()
    except (BrokenPipeError, KeyboardInterrupt):
        pass
