#!/usr/bin/env python3
"""
Quick sanity check that an attack config really changes the gPTP signals.

Usage:  python3 sanity_sweep.py "results/Gptp_Delay_20000ns-#0.vec"
Needs extract_benign_windows.py in the same folder (reuses its vector loader).

For a few watched nodes prints, before vs after the attack start (5 s):
  offGM  : mean GM-relative clock offset in ns   (node clock - masterClock clock)
  |rr-1| : mean |gmRateRatio - 1| in ppm
Expected:
  drift       lidarRR |rr-1| ~ the drift in ppm (both before and after, attack is whole-run)
  delay       lidarRR offGM shifts by ~ delay/2 after 5 s
  starvation  swFL (and its subtree: cameraFront, lidarRL) offGM / |rr-1| change after 5 s; swC/lidarRR do not
"""
import sys
import numpy as np
import extract_benign_windows as e

WATCH = ["lidarRR", "swRR", "swFL", "cameraFront", "lidarRL", "swC"]
T0, TA = 1.0, 5.0

df = e.load_vectors(sys.argv[1])
clk, rr = {}, {}
for r in df.itertuples():
    if str(r.vectime) == "nan" or str(r.vecvalue) == "nan":
        continue
    node = str(r.module).split(".")[1]
    t, v = e.arr(r.vectime), e.arr(r.vecvalue)
    if str(r.module).endswith(".clock") and r.name == "timeChanged:vector":
        clk[node] = (t, v)
    elif str(r.module).endswith(".gptp") and r.name == "gmRateRatio:vector":
        rr[node] = (t, v)

tm, vm = clk["masterClock"]
print(f"{sys.argv[1]}")
print(f"{'node':14s}{'offGM before':>14s}{'offGM after':>14s}{'|rr-1| before':>16s}{'|rr-1| after':>15s}")
for n in WATCH:
    if n not in clk:
        print(f"{n:14s} (no clock vector)"); continue
    t, v = clk[n]
    off = (v - np.interp(t, tm, vm)) * 1e9
    b, a = (t >= T0) & (t < TA), t >= TA + 0.5
    ob = off[b].mean() if b.any() else float("nan")
    oa = off[a].mean() if a.any() else float("nan")
    rb = ra = float("nan")
    if n in rr:
        tr, vr = rr[n]
        dev = np.abs(vr - 1) * 1e6
        rb = dev[(tr >= T0) & (tr < TA)].mean() if ((tr >= T0) & (tr < TA)).any() else float("nan")
        ra = dev[tr >= TA + 0.5].mean() if (tr >= TA + 0.5).any() else float("nan")
    print(f"{n:14s}{ob:14.0f}{oa:14.0f}{rb:16.1f}{ra:15.1f}")
