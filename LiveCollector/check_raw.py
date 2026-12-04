#!/usr/bin/env python3
"""
check_raw.py -- Task 33 step 1: does the collector receive exactly the offline inputs?

For every <run>.live_frer.csv / <run>.live_gptp.csv in --results, compare with the SAME run's
  <run>.frer.csv  (FrerProbeMerger log, without the ingress column)  -> must match row for row
  <run>.vec       (clock timeChanged of zone nodes + masterClock, gptp pdelay /
                   neighborRateRatio / gmRateRatio of zone nodes)     -> same samples, same order
and print the P1 preview: offset with the master clock read live vs interpolated (offline way).

Reads the text .vec directly (no opp_scavetool).

Usage (in fyp_live/):  python3 check_raw.py --results results_live
"""
import argparse, collections, csv, sys
from pathlib import Path

import numpy as np

VEC_SIGNALS = {("clock", "timeChanged:vector"): "timeChanged",
               ("gptp", "pdelay:vector"): "pdelay",
               ("gptp", "neighborRateRatio:vector"): "neighborRateRatio",
               ("gptp", "gmRateRatio:vector"): "gmRateRatio"}


def read_vec(path):
    """{(node, signal): [(time, value), ...]} for node-level clock/gptp vectors."""
    ids = {}
    with open(path) as f:
        for line in f:
            if line.startswith("vector "):
                p = line.split()
                parts = p[2].split(".")          # <network>.<node>.<clock|gptp>
                if len(parts) == 3 and (parts[2], p[3]) in VEC_SIGNALS:
                    ids[p[1]] = (parts[1], VEC_SIGNALS[(parts[2], p[3])])
    data = collections.defaultdict(list)
    with open(path) as f:
        for line in f:
            if not line[:1].isdigit():
                continue
            p = line.split()
            if p[0] in ids:
                data[ids[p[0]]].append((float(p[2]), float(p[3])))
    return data


def check_frer(live, ref):
    with open(ref) as f:
        r = [row[:4] + row[5:] for row in csv.reader(f)]       # drop "ingress"
    with open(live) as f:
        l = list(csv.reader(f))
    if r[0] != l[0]:
        return f"header differs: {r[0]} vs {l[0]}"
    if len(r) != len(l):
        return f"{len(l) - 1} live rows vs {len(r) - 1} in .frer.csv"
    for i, (a, b) in enumerate(zip(r, l)):
        if a != b:
            return f"row {i} differs: .frer.csv {a} vs live {b}"
    return None


def check_gptp(live, vec):
    ref = read_vec(vec)
    got = collections.defaultdict(list)
    master = {}
    with open(live) as f:
        for row in csv.DictReader(f):
            key = (row["node"], row["signal"])
            got[key].append((float(row["time"]), float(row["value"])))
            if row["signal"] == "timeChanged" and row["node"] != "masterClock":
                master.setdefault(row["node"], []).append(
                    (float(row["master_interp"]), float(row["master_live"])))
    problems = []
    nodes_in_zones = {n for n, _ in got}
    for key in sorted(set(ref) | set(got)):
        if key not in got:
            if key[0] in nodes_in_zones:     # a zone node's vector the collector never received
                problems.append(f"{key}: in .vec ({len(ref[key])} samples), not received live")
            continue
        if key not in ref:
            problems.append(f"{key}: received live ({len(got[key])}), not in .vec")
            continue
        a, b = np.array(ref[key]), np.array(got[key])
        if len(a) != len(b):
            problems.append(f"{key}: {len(b)} live vs {len(a)} in .vec")
            continue
        dt = np.abs(a[:, 0] - b[:, 0]).max()
        dv = np.abs(a[:, 1] - b[:, 1]) / np.maximum(np.abs(a[:, 1]), 1e-30)
        if dt > 1e-12 or dv.max() > 1e-12:
            problems.append(f"{key}: max time diff {dt:.3g} s, max rel value diff {dv.max():.3g}")
    # P1: offset = node clock - master clock. Offline = np.interp over the .vec master samples.
    # The collector's interpolated master must give the same offset (option 2); the direct
    # reading (getClockTime) is shown for reference only.
    mk = ("masterClock", "timeChanged")
    p1 = None
    if mk in ref:
        mt, mv = np.array(ref[mk]).T
        d_interp, d_live = [], []
        for (node, sig), s in got.items():
            if sig != "timeChanged" or node == "masterClock":
                continue
            t, v = np.array(s).T
            mi, ml = np.array(master[node]).T
            offl = (v - np.interp(t, mt, mv)) * 1e9
            d_interp.append(np.abs((v - mi) * 1e9 - offl))
            d_live.append(np.abs((v - ml) * 1e9 - offl))
        if d_interp:
            di, dl = np.concatenate(d_interp), np.concatenate(d_live)
            if di.max() > 0.01:     # .vec values carry ~14 digits: ~1e-4 ns noise
                problems.append(f"P1: collector offset differs from offline by up to {di.max():.4g} ns")
            p1 = (f"P1 offset, collector (interpolated) vs offline: max {di.max():.2g} ns   "
                  f"[direct reading would be: max {dl.max():.2f} ns, median {np.median(dl):.2f} ns]")
    n = sum(len(v) for v in got.values())
    return problems, n, p1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", default="results_live")
    a = ap.parse_args()
    rd = Path(a.results)
    runs = sorted(p.name[:-len(".live_frer.csv")] for p in rd.glob("*.live_frer.csv"))
    if not runs:
        sys.exit(f"no *.live_frer.csv in {rd}")
    ok = True
    for run in runs:
        print(f"== {run}")
        frer_ref = rd / f"{run}.frer.csv"
        msg = check_frer(rd / f"{run}.live_frer.csv", frer_ref) if frer_ref.exists() else "no .frer.csv"
        if msg:
            ok = False
        nrows = sum(1 for _ in open(rd / f"{run}.live_frer.csv")) - 1
        print(f"   FRER: {'SAME' if not msg else 'DIFF'}  ({nrows} rows){'  ' + msg if msg else ''}")
        vec = rd / f"{run}.vec"
        if not vec.exists():
            print("   gPTP: no .vec"); ok = False; continue
        problems, n, p1 = check_gptp(rd / f"{run}.live_gptp.csv", vec)
        print(f"   gPTP: {'SAME' if not problems else 'DIFF'}  ({n} samples)")
        for p in problems[:10]:
            print(f"      {p}")
        ok &= not problems
        if p1:
            print(f"   {p1}")
    print("\nALL SAME" if ok else "\nDIFFERENCES FOUND")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
