#!/usr/bin/env python3
"""
run_comparison.py — Three-way comparison: Local-Only vs Pooled vs Federated.

This is the Iteration 04 decision-gate experiment.

For each seed:
  1. LOCAL-ONLY:  Train 5 independent MLPs, one per zone, evaluate each
                  on its own held-out data.
  2. POOLED:      Train 1 MLP on all zones combined (centralized baseline).
                  Evaluate on combined held-out data AND per-zone held-out.
  3. FEDERATED:   Run Flower simulation (5 clients, N_ROUNDS).
                  Evaluate the final global model on each zone's held-out data.

Reports: macro-F1 mean ± std across seeds, per-zone breakdown.
"""
import argparse
import copy
import json
import sys
from pathlib import Path

import numpy as np
import torch

from model import MulticlassMLP
from dataset import (load_full_dataframe, get_feature_columns,
                     partition_by_zone, prepare_zone_datasets,
                     prepare_pooled_datasets, print_partition_summary)
from train_utils import train_one_round, evaluate, print_evaluation
from server import run_federated
from config import (SEEDS, N_ROUNDS, LOCAL_EPOCHS, RESULTS_DIR, N_CLASSES)


def run_local_only(zone_partitions, feat_cols, seed):
    """Train independent models per zone. Returns per-zone metrics."""
    n_features = len(feat_cols)
    total_epochs = N_ROUNDS * LOCAL_EPOCHS  # match total compute budget

    zone_metrics = {}
    for zone, zone_df in zone_partitions.items():
        model = MulticlassMLP(n_features)
        train_ds, val_ds, scaler, n_train = prepare_zone_datasets(
            zone_df, feat_cols, seed=seed)

        # Train for the same total epochs as federated gets
        for epoch in range(total_epochs):
            train_one_round(model, train_ds, local_epochs=1)

        metrics = evaluate(model, val_ds)
        zone_metrics[zone] = metrics
        print(f"  Local-only {zone}: macro-F1={metrics['macro_f1']:.4f} "
              f"(n_train={n_train}, n_val={metrics['n_samples']})")

    # Weighted average across zones
    total_n = sum(m["n_samples"] for m in zone_metrics.values())
    avg_f1 = sum(m["n_samples"] * m["macro_f1"]
                 for m in zone_metrics.values()) / total_n

    return {"avg_macro_f1": avg_f1, "per_zone": zone_metrics}


def run_pooled(df, feat_cols, zone_partitions, seed):
    """Train one model on all data. Returns overall + per-zone metrics."""
    n_features = len(feat_cols)
    total_epochs = N_ROUNDS * LOCAL_EPOCHS

    model = MulticlassMLP(n_features)
    train_ds, val_ds, scaler, n_train = prepare_pooled_datasets(
        df, feat_cols, seed=seed)

    for epoch in range(total_epochs):
        train_one_round(model, train_ds, local_epochs=1)

    overall = evaluate(model, val_ds)
    print(f"  Pooled overall: macro-F1={overall['macro_f1']:.4f}")

    # Also evaluate per-zone (using the pooled scaler for consistency)
    zone_metrics = {}
    for zone, zone_df in zone_partitions.items():
        _, zone_val_ds, _, _ = prepare_zone_datasets(
            zone_df, feat_cols, seed=seed)
        zm = evaluate(model, zone_val_ds)
        zone_metrics[zone] = zm
        print(f"  Pooled → Zone {zone}: macro-F1={zm['macro_f1']:.4f}")

    return {"overall": overall, "per_zone": zone_metrics,
            "avg_macro_f1": overall["macro_f1"]}


def run_all_comparisons(dataset_path=None, seeds=None):
    """Run the full three-way comparison across multiple seeds."""

    seeds = seeds or SEEDS
    df = load_full_dataframe(dataset_path)
    feat_cols = get_feature_columns(df)
    print_partition_summary(df, feat_cols)

    zone_partitions = partition_by_zone(df)

    all_results = {"local_only": [], "pooled": [], "federated": []}

    for seed in seeds:
        print(f"\n{'#'*60}")
        print(f"  SEED = {seed}")
        print(f"{'#'*60}")

        # ── 1. Local-Only ──
        print(f"\n── LOCAL-ONLY (seed={seed}) ──")
        local_res = run_local_only(zone_partitions, feat_cols, seed)
        all_results["local_only"].append(local_res["avg_macro_f1"])

        # ── 2. Pooled ──
        print(f"\n── POOLED (seed={seed}) ──")
        pooled_res = run_pooled(df, feat_cols, zone_partitions, seed)
        all_results["pooled"].append(pooled_res["avg_macro_f1"])

        # ── 3. Federated ──
        print(f"\n── FEDERATED (seed={seed}) ──")
        fed_metrics, _ = run_federated(seed=seed, dataset_path=dataset_path)
        if fed_metrics:
            fed_f1 = fed_metrics[-1]["macro_f1"]
        else:
            fed_f1 = 0.0
        all_results["federated"].append(fed_f1)

    # ── Summary ──
    print(f"\n{'='*60}")
    print(f"  THREE-WAY COMPARISON SUMMARY")
    print(f"  Seeds: {seeds}")
    print(f"  Rounds: {N_ROUNDS}  |  Local epochs/round: {LOCAL_EPOCHS}")
    print(f"{'='*60}")

    for method in ["local_only", "pooled", "federated"]:
        vals = all_results[method]
        mean = np.mean(vals)
        std = np.std(vals)
        print(f"  {method:>12s}:  macro-F1 = {mean:.4f} ± {std:.4f}  "
              f"(per-seed: {['%.4f' % v for v in vals]})")

    # Save
    RESULTS_DIR.mkdir(exist_ok=True)
    out = RESULTS_DIR / "comparison_results.json"
    with open(out, "w") as f:
        json.dump(all_results, f, indent=2)
    print(f"\nResults saved to {out}")

    return all_results


def main():
    ap = argparse.ArgumentParser(description="Three-way FL comparison")
    ap.add_argument("--dataset", type=str, default=None)
    ap.add_argument("--seeds", type=int, nargs="+", default=None,
                    help="Override seed list (e.g. --seeds 42 123)")
    ap.add_argument("--rounds", type=int, default=None)
    args = ap.parse_args()

    if args.rounds:
        import config
        config.N_ROUNDS = args.rounds

    run_all_comparisons(
        dataset_path=args.dataset,
        seeds=args.seeds,
    )


if __name__ == "__main__":
    main()
