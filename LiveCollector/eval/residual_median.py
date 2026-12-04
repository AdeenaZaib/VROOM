#!/usr/bin/env python3
"""D-2 sensitivity check helper: gPTP residuals against the MEDIAN of the other 4 zones.

The dataset keeps the primary definition, <f>_xzresid = f_zone - MEAN(f of the other 4 zones).
For the comparison, the training/evaluation script calls add_median_resid(df) and trains a
second model on <f>_xzresid_med instead of <f>_xzresid. Nothing is written to the dataset.
"""
import numpy as np, pandas as pd

def add_median_resid(df):
    feats = [c[:-len("_xzresid")] for c in df.columns if c.endswith("_xzresid")]
    key = ["run_id", "t_start"]
    out = df.copy()
    for f in feats:
        def per_window(g):
            v = g[f].to_numpy(float)
            med = np.array([np.median(np.delete(v, i)) for i in range(len(v))])
            return pd.Series(v - med, index=g.index)
        out[f + "_xzresid_med"] = out.groupby(key, group_keys=False)[[f]].apply(per_window)
    return out
