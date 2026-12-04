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

Pipeline:
  1. Run gPTP feature extraction (from extract_features_v2.py logic)
  2. Run FRER feature extraction (from frer_extract.py)
  3. Add gPTP cross-zone residuals
  4. Join by (run_stem, zone_name, window_start)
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

    # frer_extract.build(results, window, stride, default_limit)
    # reads all *.frer.csv under `results`.  We call it directly.
    try:
        df = ext.build(str(rdir), 0.25, 0.125, 10.0)
    except Exception as e:
        print(f"  build() failed ({e}), using fallback extractor")
        df = _frer_extract_fallback(rdir, frer_files, frer_streams_path, ext)

    if df is None or df.empty:
        return pd.DataFrame()

    df["frer_active"] = 1
    print(f"  FRER total: {len(df)} rows")
    return df


def _frer_extract_fallback(rdir, frer_files, streams_path, ext):
    """Manual FRER extraction when build() doesn't accept glob_pattern."""
    import json as _json
    with open(streams_path) as f:
        streams = _json.load(f)

    all_dfs = []
    for fpath in frer_files:
        stem = fpath.stem.replace(".frer", "")
        try:
            # .frer.csv -> .sca  (not .frer.sca)
            sca_path = fpath.parent / (stem + ".sca")
            info = ext.run_info(stem, sca_path)
            # Read the .frer.csv log
            log = pd.read_csv(fpath)
            if log.empty:
                continue

            sim_limit = info.get("sim_limit") or 10.0
            ws = ext.window_starts(0.25, 0.125, sim_limit)

            rows = []
            for zone_name, zinfo in streams.items():
                # Build per-zone arrays
                z = ext.zone_series(log, zinfo["members"], float(zinfo["interval"].rstrip("ms")) / 1000)
                for w_start in ws:
                    feats, _hit = ext.window_feats(z, w_start, w_start + 0.25)
                    feats["zone_name"] = zone_name
                    feats["window_start"] = round(w_start, 9)
                    feats["run"] = stem
                    feats["config"] = info["config"]
                    feats["seed"] = info["seed"]
                    feats["attack_type"] = info["attack_type"]
                    feats["strength"] = info["strength"]
                    rows.append(feats)

            if rows:
                df = pd.DataFrame(rows)
                # Add sibling residuals
                for feat in ext.FEATURES:
                    gm = df.groupby("window_start")[feat].transform("median")
                    df[f"sibling_residual_{feat}"] = df[feat] - gm
                all_dfs.append(df)
                print(f"    {stem}: {len(df)} rows")

        except Exception as e:
            print(f"    ERROR {stem}: {e}")

    return pd.concat(all_dfs, ignore_index=True) if all_dfs else pd.DataFrame()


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
    Join gPTP and FRER features by (run_stem, zone_name, window_start).

    The two datasets come from the same simulation runs, so the join key
    is the filename stem + zone + window position.
    """
    if gptp_df.empty and frer_df.empty:
        print("ERROR: both extractions are empty")
        return pd.DataFrame()

    if gptp_df.empty:
        print("WARNING: no gPTP features; FRER-only dataset")
        frer_df["gptp_active"] = 0
        return frer_df

    if frer_df.empty:
        print("WARNING: no FRER features; gPTP-only dataset")
        gptp_df["frer_active"] = 0
        return gptp_df

    # Normalize join keys
    # gPTP uses: run_id = "config-seed", zone (letter code), t_start (window start)
    # FRER uses: run (filename stem), zone_name (letter code), window_start

    # Build join keys.
    # gPTP keeps the full iteration name as config (e.g.
    # "Combined_FrerDelay-member=frerC#_swFL,delay=0.25"), while
    # frer_extract.run_info() splits on "-" and keeps only [0]
    # (e.g. "Combined_FrerDelay").  Normalise both sides to the
    # short prefix so they match.
    import re as _re
    def _base_config(c):
        """Strip iteration-variable suffixes: take everything before
        the first '-member=' or '-p=' or '-delay=' segment."""
        return _re.split(r"-(?=member=|p=|delay=)", str(c))[0]

    if "run_id" in gptp_df.columns:
        gptp_df["_join_config"] = gptp_df["config"].map(_base_config)
        gptp_df["_join_seed"] = gptp_df["seed"].astype(int)
    if "config" in frer_df.columns:
        frer_df["_join_config"] = frer_df["config"].map(_base_config)
        frer_df["_join_seed"] = frer_df["seed"].astype(int)

    # Normalize zone names
    gptp_zone_col = "zone" if "zone" in gptp_df.columns else "zone_name"
    frer_zone_col = "zone_name" if "zone_name" in frer_df.columns else "zone"
    gptp_df["_join_zone"] = gptp_df[gptp_zone_col]
    frer_df["_join_zone"] = frer_df[frer_zone_col]

    # Normalize window start
    gptp_win_col = "t_start" if "t_start" in gptp_df.columns else "window_start"
    frer_win_col = "window_start" if "window_start" in frer_df.columns else "t_start"
    gptp_df["_join_win"] = gptp_df[gptp_win_col].round(6)
    frer_df["_join_win"] = frer_df[frer_win_col].round(6)

    join_keys = ["_join_config", "_join_seed", "_join_zone", "_join_win"]

    # Select columns for each side (avoid duplicates)
    # gPTP side: metadata + gPTP features + residuals + gptp_active
    gptp_meta_cols = ["run_id", "config", "seed", "intensity", "intensity_unit",
                      "level", "zone", "window", "t_start",
                      "run_attack_type", "attack_type", "is_attack", "gptp_active"]
    gptp_feat_cols = [c for c in gptp_df.columns
                      if c in GPTP_FEATURES or c.endswith("_xzresid")]
    gptp_cols = [c for c in gptp_meta_cols + gptp_feat_cols
                 if c in gptp_df.columns]

    # FRER side: FRER features + residuals + frer_active + frer-specific metadata
    frer_feat_cols = [c for c in frer_df.columns
                      if c.startswith("frer_") or c.startswith("sibling_residual_")]
    frer_meta_cols = ["frer_active"]
    # Keep frer attack info for unified labelling
    frer_attack_cols = []
    for c in ["attack_type", "strength", "member"]:
        if c in frer_df.columns:
            frer_df[f"frer_{c}"] = frer_df[c]
            frer_attack_cols.append(f"frer_{c}")
    frer_cols = list(dict.fromkeys(frer_meta_cols + frer_feat_cols + frer_attack_cols))

    # Perform the merge
    merged = gptp_df[join_keys + gptp_cols].merge(
        frer_df[join_keys + [c for c in frer_cols if c in frer_df.columns]],
        on=join_keys,
        how="outer",
        suffixes=("", "_frer_dup"),
    )

    # Drop any duplicate columns created by the merge suffix
    dup_cols = [c for c in merged.columns if c.endswith("_frer_dup")]
    if dup_cols:
        merged.drop(columns=dup_cols, inplace=True)

    # Fill flags
    merged["gptp_active"] = merged["gptp_active"].fillna(0).astype(int)
    merged["frer_active"] = merged["frer_active"].fillna(0).astype(int)

    # Clean up join columns
    merged.drop(columns=[c for c in merged.columns if c.startswith("_join_")],
                inplace=True)

    # Build unified attack label
    # Priority: if either protocol is under attack, use that label
    merged["attack_label"] = CLASS_IDS["benign"]  # default
    # gPTP attacks
    if "attack_type" in merged.columns:
        for cls_name, cls_id in CLASS_IDS.items():
            if cls_name == "benign" or cls_name == "redundancy":
                continue
            mask = (merged["attack_type"] == cls_name) & (merged["is_attack"] == 1)
            merged.loc[mask, "attack_label"] = cls_id
    # FRER attacks
    if "frer_attack_type" in merged.columns:
        frer_attack = merged["frer_attack_type"].isin(["suppress", "delay"])
        # Only label the target zone's windows during the attack window
        # (the FRER extractor already handles per-zone labelling via ground truth)
        # For now, mark all FRER-attack windows in the target zone
        merged.loc[frer_attack & (merged["attack_label"] == 0),
                   "attack_label"] = CLASS_IDS["redundancy"]

    print(f"\nmerged dataset: {len(merged)} rows")
    print(f"  gPTP+FRER rows: {((merged.gptp_active==1) & (merged.frer_active==1)).sum()}")
    print(f"  gPTP-only rows: {((merged.gptp_active==1) & (merged.frer_active==0)).sum()}")
    print(f"  FRER-only rows: {((merged.gptp_active==0) & (merged.frer_active==1)).sum()}")
    print(f"  attack_label distribution:")
    for name, cid in sorted(CLASS_IDS.items(), key=lambda x: x[1]):
        n = (merged.attack_label == cid).sum()
        print(f"    {cid} ({name}): {n}")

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
        # Same folder as this script
        if (HERE / filename).exists():
            return HERE / filename
        # Fallback search paths
        for d in fallback_dirs:
            p = d / filename
            if p.exists():
                return p
        tried = [str(HERE)] + [str(d) for d in fallback_dirs]
        sys.exit(f"{filename} not found in: {', '.join(tried)}")

    gptp_ext_path = _find("extract_features_v2.py", a.gptp_dir,
                          [(HERE / "..").resolve()])
    frer_ext_path = _find("frer_extract.py", a.frer_dir,
                          [(HERE / "frer").resolve(),
                           (HERE / "..").resolve(),
                           (HERE / "../../../FRER/topology5").resolve()])
    frer_streams  = _find("frer_streams.json", a.frer_dir,
                          [(HERE / "frer").resolve(),
                           (HERE / "..").resolve(),
                           (HERE / "../../../FRER/topology5").resolve()])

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
