#!/usr/bin/env python3
"""Spike helper: print the raw pulse list (us, +high/-low) of one Lucci uc7216t frame.
Reimplements frame_units() from the POC lucci_proto.py. Default: DIP 1-1-1-1, 'release' (code 0)."""
import sys
T = int(sys.argv[1]) if len(sys.argv) > 1 else 337
GAP = 35
dip = [1, 1, 1, 1]
addr = 0b100000 | ((dip[0] << 4 | dip[1] << 3 | dip[2] << 2 | dip[3] << 1))
val = addr << 6  # release = button code 0
u = [1]
for i in range(11, -1, -1):
    u += [0, 1, 1] if (val >> i) & 1 else [0, 0, 1]
u += [0] * GAP
runs = []
for x in u:
    if runs and (runs[-1] > 0) == bool(x):
        runs[-1] += T if x else -T
    else:
        runs.append(T if x else -T)
print(f"# frame value 0x{val:03X} = {val:012b}", file=sys.stderr)
print(", ".join(map(str, runs)))
