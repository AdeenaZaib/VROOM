#!/usr/bin/env python3
"""
frer_early_check.py -- 03c step 7 (checklist task 23): do WITHIN-ZONE FRER features already
detect the suppression attack?

For every run's .frer.csv (FrerProbeMerger log) it builds one row per (run, zone, window) with
within-zone features computed only from what the zone's own merge switch observes
(accepted / discarded copies; the 'suppressed' ground-truth rows are used for the label only):

  n_short, n_long     copies seen per path in the window
  dup_ratio           discarded duplicates / accepted frames   (benign ~1, one path gone -> 0)
  single_frac         frames seen over one path only
  long_first_frac     fraction of frames whose first copy came over the long path
  skew_mean/std       t_long - t_short of frames seen over both paths (us)
  cad_short/long_max  largest gap between consecutive copies on each path (us)

Label: a window of the target zone is "attack" if it contains suppressed copies.

Then it reports, per feature, how well it separates attack from benign windows (ROC-AUC),
and a small MLP trained on the within-zone features only, cross-validated by RUN (no window
of a test run is ever seen in training). Results are split by attack strength (p=1.0 / p=0.2)
and by which path (short / long) was suppressed.

Usage:
  python3 frer_early_check.py results/            # all *.frer.csv in the folder
  python3 frer_early_check.py results/ --window 0.1 -o early_check_rows.csv
"""
import argparse, json, re
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
WARMUP = 0.5
TIMEOUT = 1e-3     # second copy must arrive within one period, else the frame is "single"
FEATS = ["n_short", "n_long", "dup_ratio", "single_frac", "long_first_frac",
         "skew_mean", "skew_std", "cad_short_max", "cad_long_max"]


def run_meta(name):
    m = re.search(r"member=([A-Za-z#_]+)", name)
    p = re.search(r"p=([\d.]+)", name)
    return (m.group(1).replace("#", "") if m else None, float(p.group(1)) if p else None)


def zone_windows(df, zone, members, edges, window):
    """df: this run's log rows for one zone."""
    role = {m: r for m, r in members.items()}
    obs = df[df.event.isin(["accepted", "discarded"])].copy()
    obs["role"] = obs.member.map(role)
    first = obs.groupby(["seq", "role"]).time.min().unstack()
    for r in ("short", "long"):
        if r not in first:
            first[r] = np.nan
    frame_t = first.min(axis=1)
    both = first.dropna()
    skew = (both["long"] - both["short"]) * 1e6
    single = first["short"].isna() | first["long"].isna() | ((first["long"] - first["short"]).abs() > TIMEOUT)
    long_first = first["long"] < first["short"].fillna(np.inf)
    gaps = {}
    for r in ("short", "long"):
        t = np.sort(obs[obs.role == r].groupby("seq").time.min().values)
        gaps[r] = pd.Series(np.diff(t) * 1e6, index=t[1:]) if len(t) > 1 else pd.Series(dtype=float)
    supp = df[df.event == "suppressed"].time.values
    rows = []
    for w0 in edges:
        w1 = w0 + window
        o = obs[(obs.time >= w0) & (obs.time < w1)]
        fw = (frame_t >= w0) & (frame_t < w1)
        sk = skew[(both["short"] >= w0) & (both["short"] < w1)]
        acc = (o.event == "accepted").sum()
        f = dict(zone=zone, window_start=round(w0, 6),
                 n_short=(o.role == "short").sum(), n_long=(o.role == "long").sum(),
                 dup_ratio=(o.event == "discarded").sum() / acc if acc else 0.0,
                 single_frac=single[fw].mean() if fw.any() else 0.0,
                 long_first_frac=long_first[fw].mean() if fw.any() else 0.0,
                 skew_mean=sk.mean() if len(sk) else 0.0,
                 skew_std=sk.std(ddof=0) if len(sk) else 0.0)
        for r in ("short", "long"):
            g = gaps[r][(gaps[r].index >= w0) & (gaps[r].index < w1)]
            # a path that went silent: the gap is still open at the window end
            last = obs[(obs.role == r) & (obs.time < w1)].time
            open_gap = (w1 - last.max()) * 1e6 if len(last) else window * 1e6
            f[f"cad_{r}_max"] = max(g.max() if len(g) else 0.0, open_gap)
        f["attack"] = int(((supp >= w0) & (supp < w1)).any())
        rows.append(f)
    return rows


def build(results, window):
    meta = json.loads((HERE / "frer_streams.json").read_text())
    rows = []
    for p in sorted(Path(results).glob("*.frer.csv")):
        run = p.name[:-len(".frer.csv")]
        member, prob = run_meta(run)
        log = pd.read_csv(p)
        t_end = log.time.max()
        edges = np.arange(WARMUP, t_end - window + 1e-9, window)
        for zone, m in meta.items():
            z = log[log.member.isin(m["members"])]
            for r in zone_windows(z, zone, m["members"], edges, window):
                r.update(run=run, target_member=member, p=prob,
                         target_zone=next((zz for zz, mm in meta.items() if member in mm["members"]), None),
                         target_role=meta[zone]["members"].get(member) if member else None)
                rows.append(r)
    return pd.DataFrame(rows)


def auc(y, s):
    """ROC-AUC without sklearn (rank formula); 0.5 = no separation, 1.0 / 0.0 = perfect."""
    y = np.asarray(y); s = np.asarray(s, dtype=float)
    pos, neg = s[y == 1], s[y == 0]
    if len(pos) == 0 or len(neg) == 0:
        return float("nan")
    ranks = pd.Series(np.concatenate([pos, neg])).rank().values
    return (ranks[:len(pos)].sum() - len(pos) * (len(pos) + 1) / 2) / (len(pos) * len(neg))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("results")
    ap.add_argument("--window", type=float, default=0.1, help="window length in s (use the gPTP window)")
    ap.add_argument("-o", "--out", default="early_check_rows.csv")
    a = ap.parse_args()

    df = build(a.results, a.window)
    df.to_csv(a.out, index=False)
    att = df[df.attack == 1]
    print(f"rows={len(df)}  attack windows={len(att)}  runs={df.run.nunique()}  window={a.window*1000:.0f} ms")

    # attack windows vs all benign windows (benign runs + non-target zones + clean parts of attack runs)
    benign = df[df.attack == 0]
    print("\n-- per-feature separability, ROC-AUC (0.5 = none, 1.0 or 0.0 = perfect)")
    print(f"{'feature':16s} {'all':>6s} {'p=1.0':>6s} {'p=0.2':>6s} {'short':>6s} {'long':>6s}")
    for f in FEATS:
        vals = []
        for sel in (att, att[att.p == 1.0], att[att.p == 0.2], att[att.target_role == "short"], att[att.target_role == "long"]):
            y = np.r_[np.ones(len(sel)), np.zeros(len(benign))]
            vals.append(auc(y, np.r_[sel[f].values, benign[f].values]))
        print(f"{f:16s} " + " ".join(f"{v:6.3f}" for v in vals))

    try:
        from sklearn.metrics import f1_score
        from sklearn.model_selection import GroupKFold
        from sklearn.neural_network import MLPClassifier
        from sklearn.pipeline import make_pipeline
        from sklearn.preprocessing import StandardScaler
    except ImportError:
        print("\n(sklearn not installed: skipping the MLP part; pip install scikit-learn)")
        return
    X, y, g = df[FEATS].values, df.attack.values, df.run.values
    pred = np.zeros_like(y)
    for tr, te in GroupKFold(n_splits=min(5, df.run.nunique())).split(X, y, g):
        clf = make_pipeline(StandardScaler(), MLPClassifier((32, 16), max_iter=800, random_state=0))
        clf.fit(X[tr], y[tr])
        pred[te] = clf.predict(X[te])
    df["pred"] = pred
    print("\n-- within-zone MLP, cross-validated by run")
    print(f"macro-F1 = {f1_score(y, pred, average='macro'):.3f}   F1(attack) = {f1_score(y, pred):.3f}")
    print("recall of attack windows:")
    for (p, role), s in att.assign(pred=df.loc[att.index, "pred"]).groupby(["p", "target_role"]):
        print(f"   p={p:<4}  {role:5s} path suppressed : {s.pred.mean():.3f}  (n={len(s)})")
    fp = df[(df.attack == 0)].pred.mean()
    print(f"false-alarm rate on benign windows: {fp:.4f}")


if __name__ == "__main__":
    main()
