#!/usr/bin/env python3
"""Compare frozen-calibration vs rolling baselines for FRER skew (D5) and CUSUM/EWMA/sum8 (D8).
Analysis only, on features_v1.csv. No fitted parameters -> every run is effectively held out."""
import sys, numpy as np, pandas as pd

CAL = (1.0, 3.0)     # calibration windows: t_start in [1.0, 3.0)  (attacks start at 4 s)
ROLL_N = 16          # rolling: median of the previous 16 windows (2 s)
FLOOR = 0.1          # spread floor, us
K, LAM, SUMN = 0.5, 0.2, 8

def per_run(g, mode):
    s = g["frer_skew_mean"].to_numpy(float)
    has = ~((g.frer_skew_mean == 0) & (g.frer_skew_min == 0) & (g.frer_skew_max == 0)).to_numpy()
    t = g["t_start"].to_numpy()
    cal = has & (t >= CAL[0]) & (t < CAL[1])
    med = np.median(s[cal]); spr = max(1.4826 * np.median(np.abs(s[cal] - med)), FLOOR)
    n = len(s); dev = np.zeros(n)
    for i in range(n):
        if t[i] < CAL[1] or not has[i]:
            continue
        if mode == "frozen":
            base = med
        else:
            past = s[max(0, i - ROLL_N):i][has[max(0, i - ROLL_N):i]]
            base = np.median(past)
        dev[i] = (s[i] - base) / spr
    cp = cn = e = 0.0; CP, CN, E, S8 = (np.zeros(n) for _ in range(4))
    for i in range(n):
        if t[i] >= CAL[1] and has[i]:
            cp = max(0.0, cp + dev[i] - K); cn = max(0.0, cn - dev[i] - K)
            e = LAM * dev[i] + (1 - LAM) * e
        CP[i], CN[i], E[i] = cp, cn, e
        S8[i] = dev[max(0, i - SUMN + 1):i + 1].sum()
    return pd.DataFrame({"dev": np.abs(dev), "cusum": np.maximum(CP, CN),
                         "ewma": np.abs(E), "sum8": np.abs(S8)}, index=g.index)

def main():
    d = pd.read_csv(sys.argv[1], low_memory=False,
                    usecols=["run_id", "config", "zone", "t_start", "attack_label", "frer_label",
                             "frer_skew_mean", "frer_skew_min", "frer_skew_max"])
    d = d.sort_values(["run_id", "zone", "t_start"])
    odd = d[(d.zone == "C") & (d.t_start < 4)].groupby("run_id").frer_skew_mean.median()
    odd = set(odd[odd < 0].index)
    for mode in ("frozen", "rolling"):
        f = pd.concat([per_run(g, mode) for _, g in d.groupby(["run_id", "zone"], sort=False)])
        x = d.join(f)
        frer_run = x.config.str.startswith("Combined_Frer")
        # benign reference: windows after calibration, label 0, not in an FRER-attack run's target zone tail
        ben = x[(x.t_start >= CAL[1]) & (x.attack_label == 0) & ~frer_run]
        print(f"\n=== {mode} baseline ===")
        for feat in ("dev", "cusum", "ewma", "sum8"):
            thr = np.percentile(ben[feat], 99)
            oddC = x[x.run_id.isin(odd) & (x.zone == "C") & (x.t_start >= CAL[1]) & (x.attack_label == 0)]
            # per delay-attack run: target zone rows
            rows = []
            dl = x[x.config.str.startswith("Combined_FrerDelay")]
            for rid, g in dl.groupby("run_id"):
                tz = g[g.attack_label == 4].zone.unique()
                if len(tz) != 1: continue
                g = g[g.zone == tz[0]].sort_values("t_start")
                a = g[g.attack_label == 4]; hit = a[a[feat] > thr]
                lat = (hit.t_start.min() + 0.25 - 4.0) if len(hit) else np.nan
                last = a.t_start.max(); post = g[g.t_start > last]
                back = post[post[feat] <= thr].t_start.min() - last if len(post) else np.nan
                rows.append(dict(delay=float(rid.split("delay=")[1].split("-")[0]),
                                 det=len(hit) > 0, lat=lat, cover=len(hit) / max(len(a), 1),
                                 late_cover=(a[a.t_start >= 5.0][feat] > thr).mean(), back=back))
            r = pd.DataFrame(rows).groupby("delay").agg(detected=("det", "mean"), latency_s=("lat", "median"),
                  coverage=("cover", "mean"), cover_5to6s=("late_cover", "mean"), return_s=("back", "median"))
            print(f"\n[{feat}] threshold (benign 99th pct) = {thr:.2f}   "
                  f"odd zone-C benign windows over threshold: {(oddC[feat] > thr).mean():.1%}   "
                  f"all benign over: {(ben[feat] > thr).mean():.1%}")
            print(r.round(3).to_string())


if __name__ == "__main__":
    main()
