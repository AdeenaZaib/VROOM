#!/usr/bin/env python3
"""
add_crosszone_residuals.py — add cross-zone sibling residual features.

For each of the 18 gPTP features, adds a _xzresid column:
   feature_xzresid = this_zone_value - mean(other_4_zones_in_same_run_window)

This captures whether a zone is behaving differently from its siblings,
which is the key signal for detecting localised attacks (drift on RR,
starvation on FL/RL) without the model needing to memorise zone identity.

Input:   dataset_gptp_v2.csv    (from extract_features_v2.py)
Output:  dataset_gptp_v2_xz.csv (same rows, 18 extra columns)

Usage:
  python3 add_crosszone_residuals.py                            # defaults
  python3 add_crosszone_residuals.py -i my.csv -o my_xz.csv    # custom paths
"""
import argparse
import pandas as pd
import numpy as np

# The 18 original gPTP features (must match extract_features_v2.py)
FEATURES = [
    "offGM_mean_ns", "offGM_std_ns", "offGM_absmax_ns", "offGM_slope_nsps",
    "pdelay_mean_ns", "pdelay_std_ns", "pdelay_p99_ns", "pdelay_max_ns",
    "nrr_mean_ppm", "nrr_std_ppm", "nrr_max_ppm",
    "gmrr_mean_ppm", "gmrr_std_ppm", "gmrr_max_ppm",
    "n_clock", "n_pdelay",
    "stale_clock_ms", "stale_pdelay_ms",
]


def add_residuals(df):
    """Add _xzresid columns: this zone's value minus mean of other 4 zones."""
    # Group key: same run, same window position
    gk = ["run_id", "window"]

    # For each feature, compute the per-group mean across ALL 5 zones,
    # then: residual = zone_value - (group_sum - zone_value) / 4
    #      = zone_value - (5*group_mean - zone_value) / 4
    #      = (5 * zone_value - 5 * group_mean) / 4
    #      = 5/4 * (zone_value - group_mean)
    # This avoids a slow per-row loop.

    for feat in FEATURES:
        group_mean = df.groupby(gk)[feat].transform("mean")
        # residual = value - mean_of_others
        # mean_of_others = (sum_all - this) / 4 = (5*mean - this) / 4
        df[feat + "_xzresid"] = df[feat] - (5 * group_mean - df[feat]) / 4

    return df


def main():
    ap = argparse.ArgumentParser(
        description="Add cross-zone residual features to the gPTP dataset")
    ap.add_argument("-i", "--input", default="dataset_gptp_v2.csv",
                    help="input CSV (default: dataset_gptp_v2.csv)")
    ap.add_argument("-o", "--output", default="dataset_gptp_v2_xz.csv",
                    help="output CSV (default: dataset_gptp_v2_xz.csv)")
    a = ap.parse_args()

    print(f"reading {a.input} ...")
    df = pd.read_csv(a.input)
    print(f"  {len(df)} rows, {df.run_id.nunique()} runs, "
          f"{df.zone.nunique()} zones, {df.window.nunique()} windows")

    # Sanity: every (run_id, window) should have exactly 5 zones
    group_sizes = df.groupby(["run_id", "window"]).size()
    bad = group_sizes[group_sizes != 5]
    if len(bad):
        print(f"WARNING: {len(bad)} (run_id, window) groups don't have 5 zones!")
        print(bad.head(10))

    # Check all features present
    missing = [f for f in FEATURES if f not in df.columns]
    if missing:
        raise ValueError(f"missing feature columns: {missing}")

    df = add_residuals(df)

    # Report
    xz_cols = [f + "_xzresid" for f in FEATURES]
    n_nan = int(df[xz_cols].isna().sum().sum())
    print(f"\nadded {len(xz_cols)} cross-zone residual features")
    print(f"total features: {len(FEATURES)} original + {len(xz_cols)} residual "
          f"= {len(FEATURES) + len(xz_cols)}")
    print(f"NaN cells in residuals: {n_nan}")

    # Show a quick summary: residual magnitude by zone for attack vs benign
    print(f"\nmean |offGM_mean_ns_xzresid| by zone and attack_type:")
    pivot = df.groupby(["zone", "attack_type"])["offGM_mean_ns_xzresid"].apply(
        lambda x: np.abs(x).mean()).unstack(fill_value=0)
    print(pivot.round(1).to_string())

    df.to_csv(a.output, index=False)
    print(f"\nwrote {a.output}: {len(df)} rows, "
          f"{len(FEATURES) + len(xz_cols)} feature columns")


if __name__ == "__main__":
    main()
