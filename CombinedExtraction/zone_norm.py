#!/usr/bin/env python3
"""
zone_norm.py -- D5 (per-zone skew normalisation) and D8 (EWMA / sum8) for the combined dataset.

Adds three FRER columns to the extracted CSV:

  frer_skew_dev    (frer_skew_mean - calib_median) / calib_spread                      [D5]
  frer_skew_ewma   E = LAM * dev + (1 - LAM) * E_prev                                   [D8, primary]
  frer_skew_sum8   sum of dev over the current and the 7 previous windows               [D8, ablation]

All three are SIGNED: positive = long path later than usual, negative = short path later
than usual. The model gets the signed values; threshold rules use the absolute value.

Definitions (decided 4 Dec 2026; the live collector must reproduce them exactly):

  * Frozen per-run calibration. Each (run, zone) calibrates from its OWN windows that start at
    1.0 .. 2.75 s (15 windows, data 1.0 .. 3.0 s). Assumption: no attack during 1.0 .. 3.0 s of
    a run (the first second is gPTP warm-up and is not in the dataset).
      calib_median = median(frer_skew_mean over calibration windows with skew)
      calib_spread = max(1.4826 * MAD(same windows), SPREAD_FLOOR_US)
    The baseline is fixed when the 2.75 s window closes (t = 3.0 s) and never updated.
    Why per run and frozen: in ~4 % of runs zone C sits at a different skew level (-1 .. -12 us)
    for the whole run with no attack, so one fixed value per zone fails; a rolling baseline
    learns a 2 s attack as normal (tested, see LiveCollector/eval/).
    No parameters are fitted on other runs, so there is nothing to leak between folds.
  * Scoring starts with the window that starts at 3.0 s (closes 3.25 s). For windows that start
    before 3.0 s all three columns are 0.
  * A window with no frame seen on both paths has no skew (the extractor writes 0.0 for
    skew_mean/min/max). Benign windows never lack skew; it happens during suppression attacks.
    Such a window gets dev = 0, so the EWMA DECAYS (E = (1 - LAM) * E_prev) instead of holding
    an old value, and sum8 adds 0.
  * EWMA starts at 0 at the first scored window. sum8 counts only scored windows.
  * Windows overlap (step 0.125 s), so every frame enters two consecutive updates; the
    collector updates once per window close in the same way.

Usage:
  python3 zone_norm.py --data features.csv --out features_norm.csv
  # in a script:  from zone_norm import apply;  df = apply(df)
"""
import argparse, sys

import numpy as np
import pandas as pd

CALIB_START = 1.0           # first calibration window start (s)
SCORE_START = 3.0           # first scored window start (s)
WINDOW = 0.25               # window length (s); calibration windows must END by SCORE_START
MAD_SCALE = 1.4826          # MAD -> std for a normal distribution
SPREAD_FLOOR_US = 0.1       # minimum spread (us)
EWMA_LAMBDA = 0.2
SUM_N = 8
NEW_COLS = ["frer_skew_dev", "frer_skew_ewma", "frer_skew_sum8"]


def _has_skew(df):
    return ~((df["frer_skew_mean"] == 0.0) & (df["frer_skew_min"] == 0.0)
             & (df["frer_skew_max"] == 0.0))


def _one(t, skew, has):
    """Columns for one (run, zone), rows sorted by t."""
    n = len(t)
    dev, ewma, s8 = np.zeros(n), np.zeros(n), np.zeros(n)
    cal = has & (t >= CALIB_START - 1e-9) & (t + WINDOW <= SCORE_START + 1e-9)   # starts 1.0 .. 2.75
    if not cal.any():
        raise ValueError("no calibration window with skew")
    med = float(np.median(skew[cal]))
    spread = max(MAD_SCALE * float(np.median(np.abs(skew[cal] - med))), SPREAD_FLOOR_US)
    scored = t >= SCORE_START - 1e-9
    dev[scored & has] = (skew[scored & has] - med) / spread
    e = 0.0
    hist = []
    for i in range(n):
        if not scored[i]:
            continue
        e = EWMA_LAMBDA * dev[i] + (1 - EWMA_LAMBDA) * e
        ewma[i] = e
        hist.append(dev[i])
        s8[i] = sum(hist[-SUM_N:])
    return dev, ewma, s8, med, spread


def apply(df, return_baselines=False):
    """Return a copy of df with the D5/D8 columns added. Needs run_id, zone, t_start, frer_skew_*."""
    out = df.copy()
    for c in NEW_COLS:
        out[c] = 0.0
    has = _has_skew(out).to_numpy()
    base = []
    for (rid, z), idx in out.groupby(["run_id", "zone"], sort=False).groups.items():
        idx = out.loc[idx].sort_values("t_start").index
        pos = out.index.get_indexer(idx)
        dev, ewma, s8, med, spr = _one(out.loc[idx, "t_start"].to_numpy(float),
                                       out.loc[idx, "frer_skew_mean"].to_numpy(float), has[pos])
        out.loc[idx, "frer_skew_dev"] = dev
        out.loc[idx, "frer_skew_ewma"] = ewma
        out.loc[idx, "frer_skew_sum8"] = s8
        base.append(dict(run_id=rid, zone=z, calib_median_us=med, calib_spread_us=spr))
    return (out, pd.DataFrame(base)) if return_baselines else out


def main():
    ap = argparse.ArgumentParser(description="Add frer_skew_dev / _ewma / _sum8 (D5, D8)")
    ap.add_argument("--data", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--baselines-out", default=None,
                    help="optional CSV with the calibration median/spread per (run, zone)")
    a = ap.parse_args()
    df = pd.read_csv(a.data, low_memory=False)
    out, base = apply(df, return_baselines=True)
    out.to_csv(a.out, index=False)
    if a.baselines_out:
        base.to_csv(a.baselines_out, index=False)
    print(f"wrote {a.out}: {len(out)} rows, +{len(NEW_COLS)} columns {NEW_COLS}")
    print(f"calibration spread (us): median {base.calib_spread_us.median():.3f}, "
          f"floored {int((base.calib_spread_us <= SPREAD_FLOOR_US + 1e-12).sum())} of {len(base)}")


if __name__ == "__main__":
    sys.exit(main())
