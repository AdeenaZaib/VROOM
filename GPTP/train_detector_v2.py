#!/usr/bin/env python3
"""
train_detector_v2.py — Tasks 10-13 in one script.

Leave-one-seed-out cross-validation on dataset_gptp_v2_xz.csv.
Saves per-row out-of-fold predictions for downstream analysis
(intensity sweep, seed variance, feature ablation).

Modes (via --mode):
  full      (default) train on all 36 features (18 original + 18 xzresid)
  within    train on 18 original features only (no cross-zone residuals)
  ablation  run both full and within, print comparison (Task 13)

Usage:
  python3 train_detector_v2.py                                  # Task 10: full training
  python3 train_detector_v2.py --mode ablation                  # Task 13: within vs full
  python3 train_detector_v2.py --sweep-plot                     # Task 11: intensity sweep
  python3 train_detector_v2.py --model mlp                      # use MLP instead of RF
"""
import argparse, json, os, sys, warnings
import numpy as np, pandas as pd
from sklearn.ensemble import RandomForestClassifier
from sklearn.neural_network import MLPClassifier
from sklearn.preprocessing import StandardScaler
from sklearn.pipeline import Pipeline
from sklearn.metrics import (classification_report, confusion_matrix,
                             f1_score, precision_score, recall_score)

warnings.filterwarnings("ignore", category=FutureWarning)

# ---- column sets ----
META_COLS = {"run_id", "config", "seed", "intensity", "intensity_unit",
             "level", "zone", "window", "t_start", "run_attack_type",
             "attack_type", "is_attack"}

ORIGINAL_FEATURES = [
    "offGM_mean_ns", "offGM_std_ns", "offGM_absmax_ns", "offGM_slope_nsps",
    "pdelay_mean_ns", "pdelay_std_ns", "pdelay_p99_ns", "pdelay_max_ns",
    "nrr_mean_ppm", "nrr_std_ppm", "nrr_max_ppm",
    "gmrr_mean_ppm", "gmrr_std_ppm", "gmrr_max_ppm",
    "n_clock", "n_pdelay", "stale_clock_ms", "stale_pdelay_ms",
]

XZ_FEATURES = [f + "_xzresid" for f in ORIGINAL_FEATURES]

LABEL_COL = "attack_type"
CLASSES = ["benign", "delay", "drift", "starvation"]


def get_features(df, mode):
    if mode == "within":
        return [c for c in ORIGINAL_FEATURES if c in df.columns]
    else:  # "full"
        return [c for c in ORIGINAL_FEATURES + XZ_FEATURES if c in df.columns]


def make_model(name, random_state=42):
    if name == "rf":
        return RandomForestClassifier(
            n_estimators=300, max_depth=None, min_samples_leaf=2,
            class_weight="balanced", random_state=random_state, n_jobs=-1)
    elif name == "mlp":
        return Pipeline([
            ("scaler", StandardScaler()),
            ("mlp", MLPClassifier(
                hidden_layer_sizes=(128, 64), max_iter=500,
                early_stopping=True, validation_fraction=0.15,
                random_state=random_state))
        ])
    else:
        raise ValueError(f"unknown model: {name}")


def leave_one_seed_out(df, feat_cols, model_name):
    """Train on 4 seeds, test on held-out seed. Returns df with 'pred' column."""
    seeds = sorted(df["seed"].unique())
    all_preds = []

    for hold_seed in seeds:
        train = df[df["seed"] != hold_seed]
        test  = df[df["seed"] == hold_seed].copy()

        X_train, y_train = train[feat_cols].values, train[LABEL_COL].values
        X_test = test[feat_cols].values

        model = make_model(model_name)
        model.fit(X_train, y_train)
        test["pred"] = model.predict(X_test)
        all_preds.append(test)

    return pd.concat(all_preds, ignore_index=True), model


def report_results(df, feat_cols, label, model_name):
    """Print comprehensive evaluation metrics."""
    y_true, y_pred = df[LABEL_COL], df["pred"]

    print(f"\n{'='*70}")
    print(f"  {label}  |  model={model_name}  |  features={len(feat_cols)}")
    print(f"{'='*70}")

    # Overall metrics
    macro_f1_per_seed = []
    for s in sorted(df["seed"].unique()):
        m = df["seed"] == s
        macro_f1_per_seed.append(
            f1_score(df.loc[m, LABEL_COL], df.loc[m, "pred"],
                     labels=CLASSES, average="macro"))
    mean_f1 = np.mean(macro_f1_per_seed)
    std_f1  = np.std(macro_f1_per_seed)
    print(f"\nOverall macro-F1: {mean_f1:.4f} +/- {std_f1:.4f}  (Task 12)")
    print(f"Per-seed macro-F1: {['%.4f' % x for x in macro_f1_per_seed]}")

    # Per-class report
    print(f"\nClassification report (all seeds pooled):")
    print(classification_report(y_true, y_pred, labels=CLASSES, digits=4,
                                zero_division=0))

    # Confusion matrix
    cm = confusion_matrix(y_true, y_pred, labels=CLASSES)
    print(f"Confusion matrix (rows=true, cols=pred):")
    print(f"{'':>12s}", "  ".join(f"{c:>10s}" for c in CLASSES))
    for i, c in enumerate(CLASSES):
        print(f"{c:>12s}", "  ".join(f"{cm[i,j]:10d}" for j in range(len(CLASSES))))

    # Per-zone metrics — score only over classes PRESENT in that zone (fix for C/FR artifact)
    print(f"\nPer-zone macro-F1 (scored over classes present in each zone):")
    for z in sorted(df["zone"].unique()):
        zm = df["zone"] == z
        zt, zp = df.loc[zm, LABEL_COL], df.loc[zm, "pred"]
        present = sorted(set(zt))
        f1 = f1_score(zt, zp, labels=present, average="macro", zero_division=0)
        print(f"  {z}: {f1:.4f}  (classes: {', '.join(present)})")

    # Feature importances (RF only)
    if model_name == "rf":
        # Use the last trained model (last seed fold)
        pass  # printed separately below

    return mean_f1, std_f1


def print_importances(model, feat_cols, top_n=15):
    """Print top feature importances for RF."""
    if not hasattr(model, "feature_importances_"):
        return
    imp = model.feature_importances_
    idx = np.argsort(imp)[::-1][:top_n]
    print(f"\nTop {top_n} feature importances (last fold):")
    for i in idx:
        tag = " [xz]" if feat_cols[i].endswith("_xzresid") else ""
        print(f"  {feat_cols[i]:35s} {imp[i]:.4f}{tag}")


def intensity_sweep(df):
    """Task 11: macro-F1 vs attack intensity, per attack type."""
    print(f"\n{'='*70}")
    print(f"  Task 11: Intensity Sweep — macro-F1 vs attack intensity")
    print(f"{'='*70}")

    for at in ["drift", "delay", "starvation"]:
        print(f"\n--- {at} ---")
        atm = df["run_attack_type"] == at
        sub = df[atm].copy()
        if len(sub) == 0:
            print("  no rows")
            continue

        print(f"  {'intensity':>12s}  {'unit':>10s}  {'n_rows':>6s}  {'n_attack':>8s}  {'macro-F1':>8s}")
        for (intensity, unit), g in sub.groupby(["intensity", "intensity_unit"]):
            present = sorted(set(g[LABEL_COL]))
            f1 = f1_score(g[LABEL_COL], g["pred"], labels=present,
                          average="macro", zero_division=0)
            n_att = int(g["is_attack"].sum())
            print(f"  {intensity:12g}  {unit:>10s}  {len(g):6d}  {n_att:8d}  {f1:8.4f}")

    # Also show benign-only F1
    ben = df[df["run_attack_type"] == "benign"]
    if len(ben):
        f1_ben = f1_score(ben[LABEL_COL], ben["pred"], labels=["benign"],
                          average="macro", zero_division=0)
        print(f"\nBenign-only runs: F1={f1_ben:.4f} ({len(ben)} rows)")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default="dataset_gptp_v2_xz.csv")
    ap.add_argument("--model", choices=["rf", "mlp"], default="rf")
    ap.add_argument("--mode", choices=["full", "within", "ablation"], default="full",
                    help="full=36 features, within=18 original, ablation=compare both (Task 13)")
    ap.add_argument("--sweep-plot", action="store_true",
                    help="print intensity sweep table (Task 11)")
    ap.add_argument("--save-preds", default=None,
                    help="save per-row predictions to this CSV")
    a = ap.parse_args()

    print(f"loading {a.input} ...")
    df = pd.read_csv(a.input)
    print(f"  {len(df)} rows, {df.seed.nunique()} seeds, "
          f"{df.zone.nunique()} zones")
    print(f"  class distribution:\n{df[LABEL_COL].value_counts().to_string()}")

    if a.mode == "ablation":
        # Task 13: run both within-zone and full, compare
        results = {}
        for mode in ["within", "full"]:
            feat_cols = get_features(df, mode)
            pred_df, last_model = leave_one_seed_out(df, feat_cols, a.model)
            mean_f1, std_f1 = report_results(pred_df, feat_cols,
                                             f"ABLATION: {mode}", a.model)
            if a.model == "rf":
                print_importances(last_model, feat_cols)
            results[mode] = (mean_f1, std_f1, len(feat_cols))

        print(f"\n{'='*70}")
        print(f"  Task 13 ABLATION SUMMARY")
        print(f"{'='*70}")
        w_f1, w_std, w_n = results["within"]
        f_f1, f_std, f_n = results["full"]
        print(f"  Within-zone only ({w_n} features): macro-F1 = {w_f1:.4f} +/- {w_std:.4f}")
        print(f"  Full + cross-zone ({f_n} features): macro-F1 = {f_f1:.4f} +/- {f_std:.4f}")
        print(f"  Improvement: {f_f1 - w_f1:+.4f} macro-F1")
        if f_f1 > w_f1:
            print(f"  -> Cross-zone residuals HELP: argues for pooled/centralized detector")
        else:
            print(f"  -> Cross-zone residuals don't help: per-zone federated detectors sufficient")

    else:
        feat_cols = get_features(df, a.mode)
        pred_df, last_model = leave_one_seed_out(df, feat_cols, a.model)
        report_results(pred_df, feat_cols,
                       f"Task 10: {a.mode} features", a.model)
        if a.model == "rf":
            print_importances(last_model, feat_cols)

        if a.sweep_plot:
            intensity_sweep(pred_df)

        if a.save_preds:
            pred_df.to_csv(a.save_preds, index=False)
            print(f"\nsaved predictions to {a.save_preds}")


if __name__ == "__main__":
    main()
