#!/usr/bin/env python3
"""Single-feature check of the final D5/D8 definitions (zone_norm.py), run-held-out thresholds.

Thresholds: 99th percentile of |feature| over benign windows of TRAINING runs (5 folds by run),
scored on held-out runs. Benign windows = scored windows (start >= 3.0 s) of (run, zone) pairs
that are never FRER-attacked. This supports feature choice only; it is not the detector result.
"""
import sys, numpy as np, pandas as pd
sys.path.insert(0, sys.argv[2] if len(sys.argv) > 2 else "../../CombinedExtraction")
from zone_norm import apply, SCORE_START

d = pd.read_csv(sys.argv[1], low_memory=False,
                usecols=["run_id", "config", "zone", "t_start", "attack_label",
                         "frer_skew_mean", "frer_skew_min", "frer_skew_max"])
x, base = apply(d, return_baselines=True)
for c in ("frer_skew_dev", "frer_skew_ewma", "frer_skew_sum8"):
    x["abs_" + c] = x[c].abs()
odd = set(base[(base.zone == "C") & (base.calib_median_us < 0)].run_id)
print(f"runs whose zone C calibrates to negative skew: {len(odd)}")
has4 = x.groupby(["run_id", "zone"]).attack_label.transform(lambda s: (s == 4).any())
runs = np.random.default_rng(0).permutation(x.run_id.unique())
res = {f: [] for f in ("abs_frer_skew_ewma", "abs_frer_skew_sum8", "abs_frer_skew_dev")}
for fold in range(5):
    te = set(runs[fold::5])
    tr = x[~x.run_id.isin(te)]; t = x[x.run_id.isin(te)]
    for feat in res:
        thr = np.percentile(tr[(tr.t_start >= SCORE_START) & (tr.attack_label == 0) & ~has4[tr.index]][feat], 99)
        b = t[(t.t_start >= SCORE_START) & (t.attack_label == 0) & ~has4[t.index]]
        for (rid, z), g in b.groupby(["run_id", "zone"]):
            res[feat].append(dict(kind="benign", zone=z, odd=(rid in odd and z == "C"),
                                  win=float((g[feat] > thr).mean()), n_al=int((g[feat] > thr).sum())))
        for rid, g in t[t.config.str.startswith("Combined_FrerDelay")].groupby("run_id"):
            z = g[g.attack_label == 4].zone.unique()
            if len(z) != 1: continue
            g = g[g.zone == z[0]]; a = g[g.attack_label == 4]; hit = a[a[feat] > thr]
            last = a.t_start.max(); post = g[g.t_start > last]
            res[feat].append(dict(kind="attack", delay=float(rid.split("delay=")[1].split("-")[0]),
                det=len(hit) > 0, lat=hit.t_start.min() + 0.25 - 4.0 if len(hit) else np.nan,
                cover=(a[feat] > thr).mean(), late=(a[a.t_start >= 5][feat] > thr).mean(),
                back=post[post[feat] <= thr].t_start.min() - last))
for feat, r in res.items():
    r = pd.DataFrame(r); b = r[r.kind == "benign"].copy(); a = r[r.kind == "attack"]
    al = b.n_al > 0
    print(f"\n[{feat}] benign windows over thr {b.win.mean():.2%} | benign (run,zone) with >=1 alarm "
          f"{al.mean():.1%} of {len(b)} | odd zone-C {int(al[b.odd].sum())} of {int(b.odd.sum())} | "
          f"per zone {al.groupby(b.zone).mean().round(2).to_dict()}")
    print(a.groupby("delay").agg(detected=("det", "mean"), latency_s=("lat", "median"),
          coverage=("cover", "mean"), cover_5to6s=("late", "mean"), return_s=("back", "median")).round(3).to_string())
