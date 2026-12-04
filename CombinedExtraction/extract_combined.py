#!/usr/bin/env python3
"""
extract_combined.py — unified feature extraction for combined gPTP + FRER runs.

Extracts gPTP features from .vec files AND FRER features from .frer.csv files
produced by the same simulation run, then joins them into one dataset where
every row has ALL features populated (no zero-padding).

Output: one row per (run, zone, window) with:
  - metadata columns (run_id, config, seed, zone_name, window, t_start, ...)
  - 18 gPTP features + 18 gPTP cross-zone residuals = 36 gPTP columns
  - 22 FRER features + 22 FRER sibling residuals   = 44 FRER columns
  - gptp_active, frer_active flags (both = 1 for combined runs)
  - unified attack_label: 0=benign, 1=delay, 2=drift, 3=starvation, 4=redundancy
  - frer_label (benign / suppression / delay) and target_path (short / long / none):
    FRER sub-label and attacked path, set on redundancy windows only
  - ber, load_us: the run's condition (repetition -> CONDITIONS)

Pipeline:
  1. Run gPTP feature extraction (from extract_features_v2.py logic)
  2. Run FRER feature extraction (from frer_extract.py)
  3. Add gPTP cross-zone residuals
  4. Inner join by (full run name, repetition, zone, window start)
  5. Write combined_features.csv

Usage (after running simulations):
  python3 extract_combined.py --results ./results
  python3 extract_combined.py --results ./results --out combined_features.csv

Auto-detects extract_features_v2.py, frer_extract.py, and frer_streams.json
in the same folder first, then searches parent directories.  Override with:
  python3 extract_combined.py --gptp-dir /path/to/gptp --frer-dir /path/to/frer
"""
import argparse, importlib.util, os, sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent

# ---- combined sweep metadata (mirrors extract_features_v2.py's _build_meta) ----
RUN_END = 10.0
DELAY_START = 5.0
STARVE_START = 5.0625
DRIFT_PPM   = [100, 200, 500, 1000, 2000]
DELAY_NS    = [200, 500, 1000, 5000, 20000]
STARVE_MS   = [250, 500, 1000, 2000, 4000]

# Run conditions: repetition r of every Combined_* config = CONDITIONS[r] = (BER, load).
# Keep in sync with CONDITIONS in frer/gen_topology.py (decision A3: BER and load separated,
# "cross" grid: r 0-4 vary BER at mid load, r 5-6 vary load at mid BER).
CONDITIONS = [(1e-10, 150), (1e-9, 150), (1e-8, 150), (1e-7, 150), (5e-7, 150),
              (1e-8, 300), (1e-8, 75)]   # load = mean best-effort inter-arrival in us

# CLASS_IDS for the unified label (same as frer_extract.py)
CLASS_IDS = {"benign": 0, "delay": 1, "drift": 2, "starvation": 3, "redundancy": 4}

# Map config prefix -> gPTP attack class
# (FRER attack configs produce benign gPTP signals)
COMBINED_PREFIX_TO_CLASS = {
    "Combined_Benign":    "benign",
    "Combined_Drift_":    "drift",
    "Combined_Delay_":    "delay",
    "Combined_Starve_":   "starvation",
    "Combined_FrerSuppress": "benign",   # gPTP is fine during FRER attacks
    "Combined_FrerDelay":    "benign",
}

# Which zones are affected by each gPTP attack
GPTP_AFFECTED_ZONES = {"drift": {"RR"}, "delay": {"RR"}, "starvation": {"FL", "RL"}}

# The 18 gPTP features
GPTP_FEATURES = [
    "offGM_mean_ns", "offGM_std_ns", "offGM_absmax_ns", "offGM_slope_nsps",
    "pdelay_mean_ns", "pdelay_std_ns", "pdelay_p99_ns", "pdelay_max_ns",
    "nrr_mean_ppm", "nrr_std_ppm", "nrr_max_ppm",
    "gmrr_mean_ppm", "gmrr_std_ppm", "gmrr_max_ppm",
    "n_clock", "n_pdelay",
    "stale_clock_ms", "stale_pdelay_ms",
]


def _build_combined_meta():
    """Build SWEEP_META for all Combined_* configs."""
    meta = {
        "Combined_Benign": dict(attack_type="benign", intensity=0.0, unit="",
                                 start=None, end=None, level=0),
    }
    for i, ppm in enumerate(DRIFT_PPM, 1):
        meta[f"Combined_Drift_{ppm}"] = dict(
            attack_type="drift", intensity=float(ppm), unit="ppm",
            start=0.0, end=RUN_END, level=i)
    for i, ns in enumerate(DELAY_NS, 1):
        meta[f"Combined_Delay_{ns}ns"] = dict(
            attack_type="delay", intensity=float(ns), unit="ns",
            start=DELAY_START, end=RUN_END, level=i)
    for i, ms in enumerate(STARVE_MS, 1):
        meta[f"Combined_Starve_{ms}ms"] = dict(
            attack_type="starvation", intensity=float(ms), unit="ms_outage",
            start=STARVE_START, end=STARVE_START + ms / 1000, level=i)
    # FRER attacks: gPTP is benign during these
    meta["Combined_FrerSuppress"] = dict(
        attack_type="benign", intensity=0.0, unit="", start=None, end=None, level=0)
    meta["Combined_FrerDelay"] = dict(
        attack_type="benign", intensity=0.0, unit="", start=None, end=None, level=0)
    return meta


def _import_module_from_path(name, path):
    """Import a Python module from an arbitrary file path."""
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _gptp_class_of(config):
    """Map a Combined_* config name to its gPTP attack class."""
    for prefix, cls in COMBINED_PREFIX_TO_CLASS.items():
        if config == prefix or config.startswith(prefix):
            return cls
    return "benign"  # unknown -> treat as benign gPTP


def extract_gptp_part(results_dir, gptp_extractor_path, meta):
    """
    Run the gPTP feature extraction on .vec files in results_dir.

    Imports extract_features_v2.py and uses its core functions with
    our extended SWEEP_META.
    """
    # Import the gPTP extractor module
    ext = _import_module_from_path("extract_features_v2", gptp_extractor_path)

    # Monkey-patch the SWEEP_META to include our combined configs
    original_meta = ext._build_meta()
    combined_meta = {**original_meta, **meta}

    # Also patch CONFIG_PREFIX_TO_CLASS
    original_prefix = dict(ext.CONFIG_PREFIX_TO_CLASS)
    ext.CONFIG_PREFIX_TO_CLASS.update(COMBINED_PREFIX_TO_CLASS)

    # Find all .vec files
    rdir = Path(results_dir)
    vec_files = sorted(rdir.glob("Combined_*.vec"))
    if not vec_files:
        print(f"  no Combined_*.vec files found in {rdir}")
        return pd.DataFrame()

    print(f"  found {len(vec_files)} .vec files for gPTP extraction")

    all_dfs = []
    for vec in vec_files:
        stem = vec.stem  # e.g. "Combined_Drift_2000-#1"
        # Parse config and seed from stem
        parts = stem.rsplit("-#", 1)
        config = parts[0]
        seed = int(parts[1]) if len(parts) > 1 else 0

        # Exact match first; then prefix match for FRER iteration-variable configs
        # e.g. "Combined_FrerDelay-member=frerC#_swFL,delay=0.25" -> "Combined_FrerDelay"
        meta_key = config
        if config not in combined_meta:
            meta_key = next((k for k in combined_meta if config.startswith(k + "-")), None)
        if meta_key is None:
            print(f"    skip {stem}: unknown config (not in SWEEP_META)")
            continue

        # For gPTP extraction, use the base config name (without iteration vars)
        # so compute_features can find the right metadata entry
        effective_config = meta_key
        if effective_config not in combined_meta:
            print(f"    skip {stem}: unknown config (not in SWEEP_META)")
            continue

        # Ensure combined_meta has this key for compute_features lookup
        if config not in combined_meta:
            combined_meta[config] = combined_meta[meta_key]

        try:
            # Use the extractor's core functions
            df_raw = ext.load_vectors(str(vec))
            if df_raw is None or df_raw.empty:
                print(f"    skip {stem}: no vectors")
                continue
            result_df = ext.compute_features(df_raw, config, seed, combined_meta)
            if not result_df.empty:
                all_dfs.append(result_df)
                print(f"    {stem}: {len(result_df)} rows")
        except Exception as e:
            print(f"    ERROR {stem}: {e}")

    if not all_dfs:
        return pd.DataFrame()

    df = pd.concat(all_dfs, ignore_index=True)
    df["gptp_active"] = 1

    # Restore original module state
    ext.CONFIG_PREFIX_TO_CLASS = original_prefix

    print(f"  gPTP total: {len(df)} rows from {df['config'].nunique()} configs")
    return df


def extract_frer_part(results_dir, frer_extractor_path, frer_streams_path):
    """
    Run the FRER feature extraction on .frer.csv files in results_dir.

    Imports frer_extract.py and uses its build() function.
    """
    ext = _import_module_from_path("frer_extract", frer_extractor_path)

    rdir = Path(results_dir)
    frer_files = sorted(rdir.glob("Combined_*.frer.csv"))
    if not frer_files:
        print(f"  no Combined_*.frer.csv files found in {rdir}")
        return pd.DataFrame()

    print(f"  found {len(frer_files)} .frer.csv files for FRER extraction")

    # frer_extract.build(results, window, stride, default_limit) reads all *.frer.csv under
    # `results`, computes the features PER ZONE, the sibling residuals (median of the other
    # zones) and the ground-truth label. No fallback: a re-implementation mixed the zones and
    # lost the labels, so a failure here must stop the extraction instead of hiding.
    df = ext.build(str(rdir), 0.25, 0.125, RUN_END)
    df = df[df["run"].str.startswith("Combined_")]

    if df is None or df.empty:
        return pd.DataFrame()

    df["frer_active"] = 1
    print(f"  FRER total: {len(df)} rows")
    return df


def add_gptp_crosszone_residuals(df):
    """Add _xzresid columns: this zone's value minus mean of other 4 zones.
    Replicates add_crosszone_residuals.py logic."""
    gk = ["run_id", "window"]
    for feat in GPTP_FEATURES:
        if feat not in df.columns:
            continue
        group_mean = df.groupby(gk)[feat].transform("mean")
        df[feat + "_xzresid"] = df[feat] - (5 * group_mean - df[feat]) / 4
    return df


def merge_datasets(gptp_df, frer_df):
    """
    Join gPTP and FRER rows of the SAME run, zone and window.

    Key = full config name (incl. iteration variables, e.g.
    "Combined_FrerDelay-member=frerC#_swFL,delay=0.25") + repetition + zone + window start.
    The short config name is NOT unique: Combined_FrerSuppress has 30 runs per repetition.
    Inner join: FRER windows before the gPTP warm-up (t < 1.0 s) have no gPTP features and
    are dropped instead of entering the dataset as metadata-less "benign" rows.
    """
    if gptp_df.empty or frer_df.empty:
        sys.exit("ERROR: gPTP or FRER extraction is empty -- a combined row needs both")

    g = gptp_df.copy()
    f = frer_df.copy()
    g["_k_config"] = g["config"].astype(str)
    g["_k_rep"] = g["seed"].astype(int)
    g["_k_zone"] = g["zone"].astype(str)
    g["_k_win"] = g["t_start"].round(6)
    rs = f["run"].str.rsplit("-#", n=1, expand=True)
    f["_k_config"] = rs[0]
    f["_k_rep"] = rs[1].astype(int)
    f["_k_zone"] = f["zone_name"].astype(str)
    f["_k_win"] = f["window_start"].round(6)
    keys = ["_k_config", "_k_rep", "_k_zone", "_k_win"]

    gptp_meta = ["run_id", "config", "seed", "intensity", "intensity_unit", "level", "zone",
                 "window", "t_start", "run_attack_type", "attack_type", "is_attack", "gptp_active"]
    gptp_feat = [c for c in g.columns if c in GPTP_FEATURES or c.endswith("_xzresid")]
    frer_feat = [c for c in f.columns if (c.startswith("frer_") or c.startswith("sibling_residual_"))
                 and c not in ("frer_label",)]
    f = f.rename(columns={"attack_type": "frer_attack_type", "strength": "frer_strength",
                          "label": "_frer_label_id", "target_zone": "frer_target_zone"})
    frer_keep = frer_feat + ["frer_attack_type", "frer_strength", "frer_label", "target_path",
                             "frer_target_zone", "_frer_label_id"]
    for name, d in (("gPTP", g), ("FRER", f)):
        dup = d.duplicated(keys).sum()
        if dup:
            sys.exit(f"ERROR: {dup} duplicate (run, zone, window) keys on the {name} side")

    merged = g[keys + [c for c in gptp_meta + gptp_feat if c in g.columns]].merge(
        f[keys + [c for c in frer_keep if c in f.columns]], on=keys, how="inner",
        validate="one_to_one")
    lost_g = len(g) - len(merged)
    lost_f = len(f) - len(merged)
    merged.drop(columns=keys, inplace=True)

    # run conditions (decision A3): BER and load of this run
    merged["ber"] = merged["seed"].map(lambda r: CONDITIONS[min(int(r), len(CONDITIONS) - 1)][0])
    merged["load_us"] = merged["seed"].map(lambda r: CONDITIONS[min(int(r), len(CONDITIONS) - 1)][1])

    # unified label: gPTP class where gPTP is attacked; "redundancy" only where the FRER
    # extractor's ground truth marks the window (target zone, attacked copies in the window)
    merged["attack_label"] = CLASS_IDS["benign"]
    for cls_name in ("delay", "drift", "starvation"):
        m = (merged["attack_type"] == cls_name) & (merged["is_attack"] == 1)
        merged.loc[m, "attack_label"] = CLASS_IDS[cls_name]
    frer_hit = merged["_frer_label_id"] == CLASS_IDS["redundancy"]
    both = frer_hit & (merged["attack_label"] != CLASS_IDS["benign"])
    if both.any():
        sys.exit(f"ERROR: {both.sum()} windows labelled as gPTP AND FRER attack (configs never combine both)")
    merged.loc[frer_hit, "attack_label"] = CLASS_IDS["redundancy"]
    merged.drop(columns=["_frer_label_id"], inplace=True)

    print(f"\nmerged dataset: {len(merged)} rows "
          f"(dropped {lost_g} gPTP-only and {lost_f} FRER-only rows, e.g. FRER windows < 1.0 s)")
    print("  attack_label distribution:")
    for name, cid in sorted(CLASS_IDS.items(), key=lambda x: x[1]):
        print(f"    {cid} ({name}): {(merged.attack_label == cid).sum()}")
    print("  FRER sub-labels:", merged["frer_label"].value_counts().to_dict())
    # sanity: attack labels confined to the target zone(s) of each run
    for run, grp in merged[merged.attack_label != 0].groupby("run_id"):
        zones = sorted(grp["zone"].unique())
        if grp["attack_label"].iloc[0] == CLASS_IDS["redundancy"] and len(zones) != 1:
            sys.exit(f"ERROR: FRER attack labels in {zones} of run {run} (expected one zone)")
    return merged


def main():
    ap = argparse.ArgumentParser(
        description="Extract and merge gPTP + FRER features from combined runs")
    ap.add_argument("--results", default=str(HERE / "results"),
                    help="results directory (default: combined/results)")
    ap.add_argument("--out", default=str(HERE / "combined_features.csv"),
                    help="output CSV path")
    ap.add_argument("--gptp-dir", type=Path, default=None,
                    help="directory containing extract_features_v2.py "
                         "(default: auto-detect same folder or ../)")
    ap.add_argument("--frer-dir", type=Path, default=None,
                    help="directory containing frer_extract.py and frer_streams.json "
                         "(default: auto-detect same folder or ../../../FRER/topology5)")
    ap.add_argument("--jobs", "-j", type=int, default=4)
    a = ap.parse_args()

    results = Path(a.results)
    if not results.exists():
        sys.exit(f"results directory not found: {results}")

    # Locate the extractors — auto-detect: check same folder first, then
    # fall back to the subfolder layout (GPTP/topology5/combined/).
    def _find(filename, explicit_dir, fallback_dirs):
        """Find a file: explicit dir > same folder > fallback dirs."""
        if explicit_dir is not None:
            p = explicit_dir / filename
            if p.exists():
                return p
            sys.exit(f"{filename} not found: {p}")
        # Search paths in order (frer/ before the script folder, so a stray old
        # copy in fyp/ root can't shadow the current one)
        for d in fallback_dirs:
            if d == "HERE":
                d = HERE
            p = d / filename
            if p.exists():
                return p
        tried = [str(HERE)] + [str(d) for d in fallback_dirs]
        sys.exit(f"{filename} not found in: {', '.join(tried)}")

    gptp_ext_path = _find("extract_features_v2.py", a.gptp_dir,
                          ["HERE", (HERE / "..").resolve()])
    frer_ext_path = _find("frer_extract.py", a.frer_dir,
                          [(HERE / "frer").resolve(), "HERE",
                           (HERE / "..").resolve(),
                           (HERE / "../../../FRER/topology5").resolve()])
    frer_streams  = _find("frer_streams.json", a.frer_dir,
                          [(HERE / "frer").resolve(), "HERE",
                           (HERE / "..").resolve(),
                           (HERE / "../../../FRER/topology5").resolve()])

    print(f"  gPTP extractor: {gptp_ext_path}")
    print(f"  FRER extractor: {frer_ext_path}")
    print(f"  FRER streams:   {frer_streams}")
    meta = _build_combined_meta()

    print("=" * 60)
    print("Combined feature extraction")
    print("=" * 60)

    # Step 1: gPTP extraction
    print("\n[1/4] Extracting gPTP features from .vec files ...")
    gptp_df = extract_gptp_part(str(results), str(gptp_ext_path), meta)

    # Step 2: gPTP cross-zone residuals
    if not gptp_df.empty:
        print("\n[2/4] Adding gPTP cross-zone residuals ...")
        gptp_df = add_gptp_crosszone_residuals(gptp_df)
        xz_cols = [c for c in gptp_df.columns if c.endswith("_xzresid")]
        print(f"  added {len(xz_cols)} residual columns")
    else:
        print("\n[2/4] Skipping gPTP residuals (no data)")

    # Step 3: FRER extraction
    print("\n[3/4] Extracting FRER features from .frer.csv files ...")
    frer_df = extract_frer_part(str(results), str(frer_ext_path), str(frer_streams))

    # Step 4: Merge
    print("\n[4/4] Merging gPTP + FRER features ...")
    combined = merge_datasets(gptp_df, frer_df)

    if combined.empty:
        sys.exit("no data to write")

    # Write output
    out_path = Path(a.out)
    combined.to_csv(out_path, index=False)

    # Summary
    n_feat = len([c for c in combined.columns
                  if any(c.startswith(p) for p in
                         ["offGM_", "pdelay_", "nrr_", "gmrr_", "n_clock",
                          "n_pdelay", "stale_", "frer_", "sibling_residual_"])])
    print(f"\nwrote {out_path}: {len(combined)} rows, {n_feat} feature columns")
    print(f"configs: {combined['config'].nunique() if 'config' in combined.columns else '?'}")


if __name__ == "__main__":
    main()
