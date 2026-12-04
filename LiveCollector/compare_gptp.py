#!/usr/bin/env python3
"""
compare_gptp.py -- Task 33 step 4: gPTP features, collector vs offline.

For every <run>.live_gptp_features.csv in --results: run the real extract_features_v2.py
(load_vectors + compute_features, needs opp_scavetool, i.e. `source setenv`) on the same run's .vec
add the residuals with the real extract_combined.add_gptp_crosszone_residuals(), and compare the
36 gPTP model inputs (18 features + 18 _xzresid) per (zone, window start). Labels are not compared.

Tolerance: relative 1e-9, or absolute 1e-3 for offGM_* (ns, ns/s) and 1e-6 for the rest
(different summation order; P1 interpolation agrees to ~2e-6 ns).

Usage (in fyp_live/):  python3 compare_gptp.py --results results_live --extractor extract_features_v2.py \
                            --combined extract_combined.py
"""
import argparse, importlib.util, re, sys
from pathlib import Path

import numpy as np
import pandas as pd

COLS = ["offGM_mean_ns", "offGM_std_ns", "offGM_absmax_ns", "offGM_slope_nsps",
        "pdelay_mean_ns", "pdelay_std_ns", "pdelay_p99_ns", "pdelay_max_ns",
        "nrr_mean_ppm", "nrr_std_ppm", "nrr_max_ppm", "gmrr_mean_ppm", "gmrr_std_ppm", "gmrr_max_ppm",
        "n_clock", "n_pdelay", "stale_clock_ms", "stale_pdelay_ms"]
COLS = COLS + [c + "_xzresid" for c in COLS]          # 18 features + 18 cross-zone residuals


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", default="results_live")
    ap.add_argument("--extractor", default="extract_features_v2.py")
    ap.add_argument("--combined", default="extract_combined.py")
    ap.add_argument("--rtol", type=float, default=1e-9)
    a = ap.parse_args()

    spec = importlib.util.spec_from_file_location("efv2", a.extractor)
    ef = importlib.util.module_from_spec(spec); spec.loader.exec_module(ef)
    spec = importlib.util.spec_from_file_location("extract_combined", a.combined)
    ec = importlib.util.module_from_spec(spec); spec.loader.exec_module(ec)

    rd = Path(a.results)
    runs = sorted(p.name[:-len(".live_gptp_features.csv")] for p in rd.glob("*.live_gptp_features.csv"))
    if not runs:
        sys.exit(f"no *.live_gptp_features.csv in {rd}")
    ok = True
    for run in runs:
        print(f"== {run}")
        vec = rd / f"{run}.vec"
        config, seed = run.rsplit("-#", 1)
        meta = {config: dict(attack_type="benign", intensity=0.0, unit="", start=None, end=None, level=0)}
        off = ef.compute_features(ef.load_vectors(str(vec)), config, int(seed), meta)
        off = ec.add_gptp_crosszone_residuals(off)          # exactly as for the dataset
        live = pd.read_csv(rd / f"{run}.live_gptp_features.csv")
        off["t_start"] = off["t_start"].round(6)
        live["t_start"] = live["window_start"].round(6)
        key = ["zone", "t_start"]
        m = off[key + COLS].merge(live[key + COLS], on=key, how="outer",
                                  suffixes=("_off", "_live"), indicator=True)
        only = m[m._merge != "both"]
        if len(only):
            ok = False
            print(f"   rows only on one side: {only._merge.value_counts().to_dict()}")
            print(only[key + ["_merge"]].head(5).to_string(index=False))
        m = m[m._merge == "both"]
        print(f"   {len(m)} rows compared ({m.zone.nunique()} zones, {m.t_start.min()}-{m.t_start.max()} s)")
        bad_cols = 0
        for c in COLS:
            x, y = m[c + "_off"].to_numpy(float), m[c + "_live"].to_numpy(float)
            diff = np.abs(x - y)
            rel = diff / np.maximum(np.abs(x), 1e-12)
            atol = 1e-3 if c.startswith("offGM_") else 1e-6
            bad = ((diff > atol) & (rel > a.rtol)) | (np.isnan(x) != np.isnan(y))
            if bad.any():
                bad_cols += 1
                i = int(np.argmax(np.where(bad, np.nan_to_num(rel, nan=np.inf), -1)))
                r = m.iloc[i]
                print(f"   DIFF {c}: {int(bad.sum())} rows, worst {r.zone} @ {r.t_start}: "
                      f"offline {x[i]!r} vs live {y[i]!r}")
        if bad_cols:
            ok = False
        else:
            worst = max((np.nanmax(np.abs(m[c + "_off"] - m[c + "_live"])) for c in COLS if c.startswith("offGM_")))
            print(f"   all {len(COLS)} columns SAME (within tolerance; largest offGM difference {worst:.2g})")
    print("\nALL SAME" if ok else "\nDIFFERENCES FOUND")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
