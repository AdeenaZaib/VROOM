#!/usr/bin/env python3
"""
compare_frer.py -- Task 33 step 2: FRER features, collector vs offline.

For every <run>.live_frer_features.csv in --results: run the real frer_extract.build() on the same
run's .frer.csv, add D5/D8 with the real zone_norm.apply(), and compare the 22 frer_* columns
plus frer_skew_dev / _ewma / _sum8 per (zone, window start), windows from 1.0 s on (the ones the
dataset keeps).

Tolerance: relative 1e-9 (numpy sums pairwise, the collector left to right: last-bit differences).

Parsing (P9): frer_extract reads the .frer.csv with pandas' default float parser, which is not
correctly rounded: ~1.4 % of the time stamps come out one last bit off (<= 1.8e-15 s). The collector
parses exactly (strtod). By default this script makes the offline side parse exactly too
(float_precision="round_trip"), so any remaining difference is a real one. --dataset-parse keeps the
dataset's parser: then skew-derived columns (dev / ewma / sum8) differ by ~1e-9.

Usage (in fyp_live/):  python3 compare_frer.py --results results_live --frer-dir frer --zone-norm zone_norm.py
"""
import argparse, importlib.util, shutil, sys, tempfile
from pathlib import Path

import numpy as np
import pandas as pd

COLS = ["n_short", "seqdev_short", "cad_short_mean", "cad_short_std", "cad_short_max",
        "n_long", "seqdev_long", "cad_long_mean", "cad_long_std", "cad_long_max",
        "single_count", "single_frac", "long_first_frac", "n_accepted", "dup_ratio", "ooo_count",
        "skew_mean", "skew_std", "skew_max", "skew_min", "flag_timeout", "flag_dup_ooo"]
COLS = ["frer_" + c for c in COLS] + ["frer_skew_dev", "frer_skew_ewma", "frer_skew_sum8"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", default="results_live")
    ap.add_argument("--frer-dir", default="frer", help="folder with frer_extract.py + frer_streams.json")
    ap.add_argument("--zone-norm", default="zone_norm.py", help="CombinedExtraction/zone_norm.py")
    ap.add_argument("--from", dest="t_from", type=float, default=1.0)
    ap.add_argument("--rtol", type=float, default=1e-9)
    ap.add_argument("--dataset-parse", action="store_true",
                    help="use pandas' default parser on the offline side, as the dataset did (P9)")
    a = ap.parse_args()

    spec = importlib.util.spec_from_file_location("frer_extract", Path(a.frer_dir) / "frer_extract.py")
    fe = importlib.util.module_from_spec(spec); spec.loader.exec_module(fe)
    if not a.dataset_parse:                                   # P9: exact parsing on the offline side
        _read_csv = fe.pd.read_csv
        fe.pd.read_csv = lambda *x, **k: _read_csv(*x, **{"float_precision": "round_trip", **k})
    spec = importlib.util.spec_from_file_location("zone_norm", a.zone_norm)
    zn = importlib.util.module_from_spec(spec); spec.loader.exec_module(zn)

    rd = Path(a.results)
    runs = sorted(p.name[:-len(".live_frer_features.csv")] for p in rd.glob("*.live_frer_features.csv"))
    if not runs:
        sys.exit(f"no *.live_frer_features.csv in {rd}")
    ok = True
    for run in runs:
        print(f"== {run}")
        with tempfile.TemporaryDirectory() as tmp:          # build() reads every .frer.csv in a folder
            for ext in (".frer.csv", ".sca"):
                if (rd / (run + ext)).exists():
                    shutil.copy(rd / (run + ext), Path(tmp) / (run + ext))
            off = fe.build(tmp, 0.25, 0.125, 10.0)
        off = off[off.window_start >= a.t_from - 1e-9].copy()
        off["run_id"], off["zone"], off["t_start"] = off["run"], off["zone_name"], off["window_start"]
        off = zn.apply(off)                                   # D5 / D8 exactly as for the dataset
        live = pd.read_csv(rd / f"{run}.live_frer_features.csv")
        live = live[live.window_start >= a.t_from - 1e-9]
        key = ["zone_name", "window_start"]
        off["window_start"] = off["window_start"].round(6)
        live["window_start"] = live["window_start"].round(6)
        m = off[key + COLS].merge(live[key + COLS], on=key, how="outer",
                                  suffixes=("_off", "_live"), indicator=True)
        only = m[m._merge != "both"]
        if len(only):
            ok = False
            print(f"   rows only on one side: {only._merge.value_counts().to_dict()}")
            print(only[key + ["_merge"]].head(5).to_string(index=False))
        m = m[m._merge == "both"]
        print(f"   {len(m)} rows compared ({m.zone_name.nunique()} zones, "
              f"{m.window_start.min()}-{m.window_start.max()} s)")
        bad_cols = 0
        for c in COLS:
            x, y = m[c + "_off"].to_numpy(float), m[c + "_live"].to_numpy(float)
            diff = np.abs(x - y)
            rel = diff / np.maximum(np.abs(x), 1e-12)
            bad = (diff > 1e-9) & (rel > a.rtol)
            if bad.any():
                bad_cols += 1
                i = np.argmax(np.where(bad, rel, -1))
                r = m.iloc[i]
                print(f"   DIFF {c}: {bad.sum()} rows, worst {r.zone_name} @ {r.window_start}: "
                      f"offline {x[i]!r} vs live {y[i]!r}")
        if bad_cols:
            ok = False
        else:
            print(f"   all {len(COLS)} columns SAME (within tolerance)")
    print("\nALL SAME" if ok else "\nDIFFERENCES FOUND")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
