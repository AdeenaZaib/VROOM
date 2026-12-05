#!/usr/bin/env python3
"""
save_model.py — Train and save model artifacts for inference / demo.

Saves:
  models/federated_global.pt     — final global MLP state_dict
  models/local_<zone>.pt         — per-zone local-only MLP state_dict (5 files)
  models/pooled.pt               — centralized MLP state_dict
  models/scalers.pkl             — {zone: fitted StandardScaler} for per-zone inference
  models/pooled_scaler.pkl       — single scaler for pooled model
  models/feature_columns.json    — ordered list of feature column names
  models/model_info.json         — metadata (n_features, n_classes, architecture, seed, rounds)
"""
import argparse
import json
import pickle
from pathlib import Path

import numpy as np
import torch

from model import MulticlassMLP
from dataset import (load_full_dataframe, get_feature_columns,
                     partition_by_zone, prepare_zone_datasets,
                     prepare_pooled_datasets, print_partition_summary)
from train_utils import train_one_round, evaluate
from config import (N_ROUNDS, LOCAL_EPOCHS, N_CLASSES, HIDDEN_LAYERS,
                    DROPOUT, USE_BATCHNORM, ZONES)


MODELS_DIR = Path("models")


def save_local_only(zone_partitions, feat_cols, seed):
    """Train and save independent per-zone models + per-zone scalers."""
    n_features = len(feat_cols)
    total_epochs = N_ROUNDS * LOCAL_EPOCHS
    scalers = {}

    for zone, zone_df in zone_partitions.items():
        model = MulticlassMLP(n_features)
        train_ds, val_ds, scaler, n_train = prepare_zone_datasets(
            zone_df, feat_cols, seed=seed)

        for epoch in range(total_epochs):
            train_one_round(model, train_ds, local_epochs=1)

        metrics = evaluate(model, val_ds)
        print(f"  Local {zone}: macro-F1={metrics['macro_f1']:.4f}")

        # Save model
        torch.save(model.state_dict(), MODELS_DIR / f"local_{zone}.pt")
        scalers[zone] = scaler

    # Save all zone scalers (needed for inference on any model type)
    with open(MODELS_DIR / "scalers.pkl", "wb") as f:
        pickle.dump(scalers, f)
    print(f"  Saved {len(scalers)} zone scalers → models/scalers.pkl")

    return scalers


def save_pooled(df, feat_cols, seed):
    """Train and save the centralized (pooled) model."""
    n_features = len(feat_cols)
    total_epochs = N_ROUNDS * LOCAL_EPOCHS

    model = MulticlassMLP(n_features)
    train_ds, val_ds, scaler, n_train = prepare_pooled_datasets(
        df, feat_cols, seed=seed)

    for epoch in range(total_epochs):
        train_one_round(model, train_ds, local_epochs=1)

    metrics = evaluate(model, val_ds)
    print(f"  Pooled: macro-F1={metrics['macro_f1']:.4f}")

    torch.save(model.state_dict(), MODELS_DIR / "pooled.pt")

    with open(MODELS_DIR / "pooled_scaler.pkl", "wb") as f:
        pickle.dump(scaler, f)
    print(f"  Saved → models/pooled.pt, models/pooled_scaler.pkl")


def save_federated(feat_cols, seed, dataset_path=None):
    """Run federated training and save the final global model.

    Flower simulation doesn't directly expose the final global model object,
    so we reconstruct it from the final round's parameters.
    """
    import flwr as fl
    from flwr.server.strategy import FedAvg
    from client import ZoneClient
    from dataset import load_full_dataframe, partition_by_zone

    n_features = len(feat_cols)

    df = load_full_dataframe(dataset_path)
    zone_partitions = partition_by_zone(df)
    zone_list = list(zone_partitions.keys())

    # We'll capture the final global parameters via a custom strategy
    final_params = {}

    class SaveFedAvg(FedAvg):
        """FedAvg that captures the final global model parameters."""

        def aggregate_fit(self, server_round, results, failures):
            aggregated = super().aggregate_fit(server_round, results, failures)
            if aggregated is not None:
                parameters, metrics = aggregated
                # Store the latest aggregated parameters
                final_params["parameters"] = parameters
                final_params["round"] = server_round
            return aggregated

    def client_fn(cid: str):
        idx = int(cid)
        zone = zone_list[idx]
        return ZoneClient(
            zone, zone_partitions[zone], feat_cols, seed=seed
        ).to_client()

    def fit_metrics_aggregation_fn(metrics_list):
        total_samples = sum(n for n, _ in metrics_list)
        avg_loss = sum(n * m["train_loss"] for n, m in metrics_list) / total_samples
        return {"train_loss": avg_loss}

    def evaluate_metrics_aggregation_fn(metrics_list):
        total_samples = sum(n for n, _ in metrics_list)
        avg_f1 = sum(n * m["macro_f1"] for n, m in metrics_list) / total_samples
        return {"macro_f1": avg_f1}

    strategy = SaveFedAvg(
        fraction_fit=1.0,
        fraction_evaluate=1.0,
        min_fit_clients=len(zone_list),
        min_evaluate_clients=len(zone_list),
        min_available_clients=len(zone_list),
        on_fit_config_fn=lambda rnd: {"local_epochs": LOCAL_EPOCHS},
        fit_metrics_aggregation_fn=fit_metrics_aggregation_fn,
        evaluate_metrics_aggregation_fn=evaluate_metrics_aggregation_fn,
    )

    print(f"\n  Running federated training ({N_ROUNDS} rounds)...")
    fl.simulation.start_simulation(
        client_fn=client_fn,
        num_clients=len(zone_list),
        config=fl.server.ServerConfig(num_rounds=N_ROUNDS),
        strategy=strategy,
    )

    # Reconstruct the global model from captured parameters
    if "parameters" in final_params:
        from flwr.common import parameters_to_ndarrays
        ndarrays = parameters_to_ndarrays(final_params["parameters"])

        model = MulticlassMLP(n_features)
        params_dict = zip(model.state_dict().keys(), ndarrays)
        state_dict = {k: torch.tensor(v) for k, v in params_dict}
        model.load_state_dict(state_dict, strict=True)

        torch.save(model.state_dict(), MODELS_DIR / "federated_global.pt")
        print(f"  Saved → models/federated_global.pt (round {final_params['round']})")
    else:
        print("  ERROR: No parameters captured from federated training!")


def main():
    ap = argparse.ArgumentParser(
        description="Train all three model variants and save for inference")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--dataset", type=str, default=None)
    ap.add_argument("--rounds", type=int, default=None)
    ap.add_argument("--only", type=str, default=None,
                    choices=["local", "pooled", "federated"],
                    help="Save only one variant (default: all three)")
    args = ap.parse_args()

    if args.rounds:
        import config
        config.N_ROUNDS = args.rounds

    MODELS_DIR.mkdir(exist_ok=True)

    # Load dataset
    df = load_full_dataframe(args.dataset)
    feat_cols = get_feature_columns(df)
    n_features = len(feat_cols)
    print_partition_summary(df, feat_cols)
    zone_partitions = partition_by_zone(df)

    # Save feature columns (needed to know which columns to extract at inference)
    with open(MODELS_DIR / "feature_columns.json", "w") as f:
        json.dump(feat_cols, f, indent=2)
    print(f"Saved {len(feat_cols)} feature columns → models/feature_columns.json")

    # Save model metadata
    model_info = {
        "n_features": n_features,
        "n_classes": N_CLASSES,
        "hidden_layers": HIDDEN_LAYERS,
        "dropout": DROPOUT,
        "use_batchnorm": USE_BATCHNORM,
        "seed": args.seed,
        "n_rounds": N_ROUNDS,
        "local_epochs": LOCAL_EPOCHS,
        "zones": ZONES,
    }
    with open(MODELS_DIR / "model_info.json", "w") as f:
        json.dump(model_info, f, indent=2)
    print(f"Saved model metadata → models/model_info.json")

    # Train and save
    if args.only is None or args.only == "local":
        print(f"\n{'='*50}")
        print("  SAVING LOCAL-ONLY MODELS")
        print(f"{'='*50}")
        save_local_only(zone_partitions, feat_cols, args.seed)

    if args.only is None or args.only == "pooled":
        print(f"\n{'='*50}")
        print("  SAVING POOLED MODEL")
        print(f"{'='*50}")
        save_pooled(df, feat_cols, args.seed)

    if args.only is None or args.only == "federated":
        print(f"\n{'='*50}")
        print("  SAVING FEDERATED MODEL")
        print(f"{'='*50}")
        save_federated(feat_cols, args.seed, args.dataset)

    print(f"\n{'='*50}")
    print(f"  ALL DONE — saved to {MODELS_DIR}/")
    print(f"{'='*50}")
    print(f"\nFiles:")
    for p in sorted(MODELS_DIR.iterdir()):
        size_kb = p.stat().st_size / 1024
        print(f"  {p.name:30s}  ({size_kb:.1f} KB)")


if __name__ == "__main__":
    main()
