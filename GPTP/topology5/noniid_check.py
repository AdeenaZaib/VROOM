#!/usr/bin/env python3
"""
Task 5 - non-IID check: do per-zone BENIGN feature distributions differ?

Input : one CSV with at least a zone column, a seed column and numeric feature columns
        (one row = one window/sample of one zone in one run).
Output: noniid_results_pairs.csv    (every feature x zone pair: KS D, p, normalised Wasserstein)
        noniid_results_summary.csv  (per feature: between-zone vs within-zone distance)

Why a within-zone null?  With thousands of correlated windows, KS p-values are
always ~0, so they prove nothing.  The honest question is: are zones further
apart than the SAME zone is from itself across different seeds?  If a feature
varies as much across seeds as across zones (e.g. anything that measures the
grandmaster's random drift), it is not a zone-discriminating feature.

Usage:
  python3 noniid_check.py benign_features.csv --features pdelay_mean pdelay_std dmts_std
  python3 noniid_check.py benign_features.csv            # uses all numeric columns
Options: --zone-col zone --seed-col seed --filter "is_attack == 0"
"""
import argparse, itertools
import numpy as np, pandas as pd
from scipy.stats import ks_2samp, wasserstein_distance

ap = argparse.ArgumentParser()
ap.add_argument("csv")
ap.add_argument("--features", nargs="+")
ap.add_argument("--zone-col", default="zone")
ap.add_argument("--seed-col", default="seed")
ap.add_argument("--filter", default="is_attack == 0", help="pandas query; '' for none")
ap.add_argument("--out", default="noniid_results")
a = ap.parse_args()

df = pd.read_csv(a.csv)
if a.filter:
    df = df.query(a.filter)
skip = {a.seed_col, "is_attack", "intensity", "run_id"}
feats = a.features or [c for c in df.select_dtypes("number").columns if c not in skip]
zones = sorted(df[a.zone_col].unique())
seeds = sorted(df[a.seed_col].unique())
print(f"zones={zones}  seeds={seeds}  rows={len(df)}  features={len(feats)}")
if len(seeds) < 2:
    print("WARNING: need >= 2 seeds for the within-zone null; ratio will be NaN.")

def scale_of(x):
    q75, q25 = np.percentile(x, [75, 25])
    s = q75 - q25
    return s if s > 0 else (np.std(x) or np.nan)

pair_rows, summ_rows = [], []
for f in feats:
    allv = df[f].dropna().values
    sc = scale_of(allv) if len(allv) else np.nan
    if not np.isfinite(sc):
        print(f"skip {f}: zero spread"); continue
    # between zones
    bw = []
    for za, zb in itertools.combinations(zones, 2):
        x = df.loc[df[a.zone_col] == za, f].dropna().values
        y = df.loc[df[a.zone_col] == zb, f].dropna().values
        if len(x) < 2 or len(y) < 2: continue
        ks = ks_2samp(x, y)
        w = wasserstein_distance(x, y) / sc
        bw.append(w)
        pair_rows.append(dict(feature=f, zone_a=za, zone_b=zb, ks_D=ks.statistic,
                              ks_p=ks.pvalue, wasserstein_norm=w))
    # within zone, across seeds (null)
    ww = []
    for z in zones:
        sub = df[df[a.zone_col] == z]
        for s1, s2 in itertools.combinations(seeds, 2):
            x = sub.loc[sub[a.seed_col] == s1, f].dropna().values
            y = sub.loc[sub[a.seed_col] == s2, f].dropna().values
            if len(x) < 2 or len(y) < 2: continue
            ww.append(wasserstein_distance(x, y) / sc)
    between = float(np.mean(bw)) if bw else np.nan
    within = float(np.mean(ww)) if ww else np.nan
    summ_rows.append(dict(feature=f, between_zone_W=between, within_zone_seed_W=within,
                          ratio=between / within if within else np.nan,
                          min_pair_W=float(np.min(bw)) if bw else np.nan))

pairs = pd.DataFrame(pair_rows)
summ = pd.DataFrame(summ_rows).sort_values("ratio", ascending=False)
pairs.to_csv(a.out + "_pairs.csv", index=False)
summ.to_csv(a.out + "_summary.csv", index=False)

pd.set_option("display.width", 160, "display.float_format", "{:.3f}".format)
print("\n== Summary (ratio >> 1 means zones differ more than seeds do) ==")
print(summ.to_string(index=False))
if len(summ):
    top = summ.iloc[0]["feature"]
    print(f"\n== Pairwise table for best feature: {top} ==")
    print(pairs[pairs.feature == top].drop(columns="feature").to_string(index=False))
print(f"\nWrote {a.out}_pairs.csv and {a.out}_summary.csv")
print("Rule of thumb (heuristic, state it as such in the report): ratio > 2 = clearly zone-dependent;"
      " ratio ~ 1 = seed noise dominates, drop or fix that feature.")
