#!/usr/bin/env python3
"""
frer_eval.py -- CARAZONE 03c, task 29: does cross-zone comparison add value for FRER?

Input: the table written by frer_extract.py (one row per run, zone, window).
Trains the same classifier on three feature arms and compares them:

  within    the 22 frer_* features of the zone itself        (no sibling exchange needed)
  residual  the 22 sibling_residual_frer_* features           (zone minus median of siblings)
  both      all 44

Protocol
  * binary task per window: redundancy attack (label 4) vs benign (0)
  * cross-validation grouped by RUN (GroupKFold, 5 folds): no window of a test run is ever
    seen in training, so overlapping windows cannot leak
  * class balance: attack rows are oversampled in each training fold (MLPClassifier has no
    class_weight); test folds are untouched
  * models: MLP (32,16) -- the model of the plan -- and logistic regression as a sanity check
  * reported: macro-F1 overall and per attack type, recall per attack strength and per seed
    (seed 0/1/2 = BER 1e-10/1e-8/1e-7 and low/mid/high load), and the false-alarm rate on
    benign windows. Two subsets are reported separately, as agreed in the handoff:
    "plain suppression" (p = 1, 0.2, 0.01) and "subtle delay" (d = 0.25 .. 2 us).

Usage:
  python3 frer_eval.py --features frer_features.csv
  python3 frer_eval.py --features frer_features.csv --models mlp      # faster
"""
import argparse, warnings

import numpy as np
import pandas as pd
from sklearn.exceptions import ConvergenceWarning
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import f1_score, roc_auc_score
from sklearn.model_selection import GroupKFold
from sklearn.neural_network import MLPClassifier
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

warnings.filterwarnings("ignore", category=ConvergenceWarning)


def arms(df):
    within = [c for c in df.columns if c.startswith("frer_") and c != "frer_active"]
    resid = [c for c in df.columns if c.startswith("sibling_residual_frer_")]
    return {"within": within, "residual": resid, "both": within + resid}


def model(name):
    if name == "mlp":
        return make_pipeline(StandardScaler(), MLPClassifier((32, 16), max_iter=300, early_stopping=True,
                                                             random_state=0))
    return make_pipeline(StandardScaler(), LogisticRegression(max_iter=2000))


def oversample(X, y, rng):
    pos, neg = np.where(y == 1)[0], np.where(y == 0)[0]
    if len(pos) == 0:
        return X, y
    extra = rng.choice(pos, size=max(len(neg) - len(pos), 0), replace=True)
    idx = np.concatenate([neg, pos, extra])
    rng.shuffle(idx)
    return X[idx], y[idx]


def cross_val(df, cols, name, folds=5, seed=0):
    X, y, g = df[cols].values.astype(float), (df.label.values != 0).astype(int), df.run.values
    pred, score = np.zeros_like(y), np.zeros(len(y))
    rng = np.random.default_rng(seed)
    for tr, te in GroupKFold(n_splits=folds).split(X, y, g):
        Xtr, ytr = oversample(X[tr], y[tr], rng)
        clf = model(name).fit(Xtr, ytr)
        pred[te] = clf.predict(X[te])
        score[te] = clf.predict_proba(X[te])[:, 1]
    return pred, score


def report(df, results, title, subset):
    att = df.attack_type == subset if subset else np.ones(len(df), bool)
    # benign windows are shared: evaluate each subset as "its attack windows + all benign windows"
    sel = att | (df.label == 0)
    print(f"\n== {title}")
    y = (df.label[sel] != 0).astype(int)
    print(f"   {'arm':10s} {'macro-F1':>9s} {'F1(att)':>8s} {'AUC':>6s} {'false-al.':>9s}")
    for arm, (pred, score) in results.items():
        p, s = pred[sel], score[sel]
        print(f"   {arm:10s} {f1_score(y, p, average='macro'):9.3f} {f1_score(y, p):8.3f} "
              f"{roc_auc_score(y, s):6.3f} {p[y.values == 0].mean():9.4f}")


def per_strength(df, results, subset):
    a = df[(df.label != 0) & (df.attack_type == subset)]
    def order(st):
        k, v = st.split("=")
        return -float(v.rstrip("us"))
    sts = sorted(a.strength.unique(), key=order)
    seeds = sorted(df.seed.unique())
    print(f"   recall per strength ({'  '.join(results)}), and per seed for each arm:")
    for st in sts:
        m = (df.label != 0) & (df.strength == st)
        line = "  ".join(f"{pred[m].mean():.3f}" for pred, _ in results.values())
        by_seed = " | ".join(
            arm + " " + "/".join(f"{pred[m & (df.seed == k)].mean():.2f}" for k in seeds)
            for arm, (pred, _) in results.items())
        print(f"     {st:<9s} {line}     seed 0/1/2: {by_seed}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--features", default="frer_features.csv")
    ap.add_argument("--models", default="mlp,logreg")
    a = ap.parse_args()

    df = pd.read_csv(a.features)
    df["attack_type"] = df.attack_type.fillna("")
    df["strength"] = df.strength.fillna("")
    feats = arms(df)
    print(f"{len(df)} windows, {int((df.label != 0).sum())} attack, {df.run.nunique()} runs; "
          f"arms: " + ", ".join(f"{k}={len(v)}" for k, v in feats.items()))
    for name in a.models.split(","):
        print(f"\n################ model: {name}")
        results = {arm: cross_val(df, cols, name) for arm, cols in feats.items()}
        report(df, results, "ALL attacks", None)
        report(df, results, "plain SUPPRESSION (p = 1 / 0.2 / 0.01)", "suppress")
        per_strength(df, results, "suppress")
        report(df, results, "subtle DELAY (d = 2 / 1 / 0.5 / 0.25 us)", "delay")
        per_strength(df, results, "delay")


if __name__ == "__main__":
    main()
