#!/usr/bin/env python3
"""
frer_envelope.py -- 03c step 5: benign arrival-skew envelope per zone.

Reads the FrerProbeMerger log (<run>.frer.csv) and frer_streams.json, and for every frame of
each zone's replicated stream computes

    skew = t_long - t_short     (us)

the arrival time of the long-path copy minus the short-path copy at the zone's merge switch
(negative = the long copy arrived first). The per-zone distribution of this skew is the benign
envelope that a subtle attack (step 8) would have to stay inside. Also reported: the cadence
(inter-arrival time) of each path's copies, whose spread shows how regular each path is.

Usage:
  python3 frer_envelope.py "results/Frer_Ring-#0"
  python3 frer_envelope.py "results/Frer_Ring-#0" --csv skew_envelope.csv
"""
import argparse, csv, json, statistics as st
from pathlib import Path

HERE = Path(__file__).resolve().parent
WARMUP = 0.5   # s, skip gPTP convergence


def pct(xs, q):
    xs = sorted(xs)
    if not xs:
        return float("nan")
    k = (len(xs) - 1) * q
    lo, hi = int(k), min(int(k) + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("run", help='run stem, e.g. "results/Frer_Ring-#0"')
    ap.add_argument("--csv", help="write the per-zone envelope table here")
    a = ap.parse_args()

    meta = json.loads((HERE / "frer_streams.json").read_text())
    role = {mem: (zone, r) for zone, m in meta.items() for mem, r in m["members"].items()}

    # first arrival of each (zone, seq, role)
    arr = {}
    with open(f"{a.run}.frer.csv") as f:
        for row in csv.DictReader(f):
            if row["event"] not in ("accepted", "discarded") or row["member"] not in role:
                continue
            zone, r = role[row["member"]]
            key = (zone, int(row["seq"]), r)
            t = float(row["time"])
            if key not in arr or t < arr[key]:
                arr[key] = t

    out = []
    print(f"== {a.run}   benign envelope after {WARMUP}s warm-up (us)")
    print(f"{'zone':4s} {'frames':>6s} {'mean':>7s} {'std':>7s} {'min':>7s} {'p1':>7s} {'p50':>7s} "
          f"{'p99':>7s} {'max':>7s}   {'cad_short_std':>13s} {'cad_long_std':>12s}")
    for zone in meta:
        seqs = sorted({s for (z, s, r) in arr if z == zone})
        skew, ts, tl = [], [], []
        for s in seqs:
            a_s, a_l = arr.get((zone, s, "short")), arr.get((zone, s, "long"))
            if a_s is None or a_l is None or min(a_s, a_l) < WARMUP:
                continue
            skew.append((a_l - a_s) * 1e6)
            ts.append(a_s); tl.append(a_l)
        cad = lambda t: [(b - a_) * 1e6 for a_, b in zip(sorted(t), sorted(t)[1:])]
        cs, cl = cad(ts), cad(tl)
        r = dict(zone=zone, frames=len(skew), mean=st.fmean(skew), std=st.pstdev(skew),
                 min=min(skew), p1=pct(skew, .01), p50=pct(skew, .5), p99=pct(skew, .99), max=max(skew),
                 cad_short_std=st.pstdev(cs), cad_long_std=st.pstdev(cl))
        out.append(r)
        print(f"{zone:4s} {r['frames']:6d} {r['mean']:7.3f} {r['std']:7.3f} {r['min']:7.3f} {r['p1']:7.3f} "
              f"{r['p50']:7.3f} {r['p99']:7.3f} {r['max']:7.3f}   {r['cad_short_std']:13.3f} {r['cad_long_std']:12.3f}")
    width = [r["max"] - r["min"] for r in out]
    print(f"envelope width (max - min) per zone: " + ", ".join(f"{r['zone']}={w:.3f}us" for r, w in zip(out, width)))
    if max(width) < 0.01:
        print("NOTE: zero-width envelope -- every frame has the same skew (fully deterministic benign traffic).")
    if a.csv:
        with open(a.csv, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(out[0]))
            w.writeheader(); w.writerows(out)
        print(f"-> {a.csv}")


if __name__ == "__main__":
    main()
