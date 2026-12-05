"""
server.py — Flower federated training with simulation.

Runs all 5 zone-clients on one machine. Each round:
  1. Server sends global MLP weights to all 5 clients
  2. Each client trains LOCAL_EPOCHS on its own zone's data
  3. Each client sends updated weights back
  4. Server averages them (weighted by sample count) → new global model
  5. Repeat for N_ROUNDS
"""
import json
import sys
from pathlib import Path

import flwr as fl
from flwr.server.strategy import FedAvg

from client import ZoneClient
from dataset import (load_full_dataframe, get_feature_columns,
                     partition_by_zone, print_partition_summary)
from config import (ZONES, N_ROUNDS, FRACTION_FIT, FRACTION_EVALUATE,
                    LOCAL_EPOCHS, RESULTS_DIR)


def run_federated(seed=42, dataset_path=None):
    """Run one federated training experiment and return per-round metrics."""

    # ── Load and partition ──
    df = load_full_dataframe(dataset_path)
    feat_cols = get_feature_columns(df)
    print_partition_summary(df, feat_cols)

    zone_partitions = partition_by_zone(df)

    # ── Build client factory ──
    zone_list = list(zone_partitions.keys())

    def client_fn(cid: str):
        idx = int(cid)
        zone = zone_list[idx]
        return ZoneClient(
            zone, zone_partitions[zone], feat_cols, seed=seed
        ).to_client()

    # ── Aggregation strategy ──
    round_metrics = []

    def fit_metrics_aggregation_fn(metrics_list):
        """Aggregate training metrics from all clients."""
        total_samples = sum(n for n, _ in metrics_list)
        avg_loss = sum(n * m["train_loss"] for n, m in metrics_list) / total_samples
        return {"train_loss": avg_loss}

    def evaluate_metrics_aggregation_fn(metrics_list):
        """Aggregate evaluation metrics from all clients."""
        total_samples = sum(n for n, _ in metrics_list)
        avg_f1 = sum(n * m["macro_f1"] for n, m in metrics_list) / total_samples
        avg_acc = sum(n * m["accuracy"] for n, m in metrics_list) / total_samples

        per_zone = {m["zone"]: m["macro_f1"] for _, m in metrics_list}
        result = {
            "macro_f1": avg_f1,
            "accuracy": avg_acc,
        }
        result.update({f"f1_{z}": f1 for z, f1 in per_zone.items()})
        round_metrics.append(result)
        return result

    strategy = FedAvg(
        fraction_fit=FRACTION_FIT,
        fraction_evaluate=FRACTION_EVALUATE,
        min_fit_clients=len(zone_list),
        min_evaluate_clients=len(zone_list),
        min_available_clients=len(zone_list),
        on_fit_config_fn=lambda rnd: {"local_epochs": LOCAL_EPOCHS},
        fit_metrics_aggregation_fn=fit_metrics_aggregation_fn,
        evaluate_metrics_aggregation_fn=evaluate_metrics_aggregation_fn,
    )

    # ── Run simulation ──
    print(f"\n{'='*60}")
    print(f"  FEDERATED TRAINING  |  seed={seed}  |  {N_ROUNDS} rounds")
    print(f"  {len(zone_list)} zones: {zone_list}")
    print(f"{'='*60}\n")

    history = fl.simulation.start_simulation(
        client_fn=client_fn,
        num_clients=len(zone_list),
        config=fl.server.ServerConfig(num_rounds=N_ROUNDS),
        strategy=strategy,
    )

    # ── Print results ──
    print(f"\n{'='*60}")
    print(f"  FEDERATED RESULTS  |  seed={seed}")
    print(f"{'='*60}")
    if round_metrics:
        final = round_metrics[-1]
        print(f"  Final global macro-F1: {final['macro_f1']:.4f}")
        print(f"  Final global accuracy: {final['accuracy']:.4f}")
        for z in zone_list:
            key = f"f1_{z}"
            if key in final:
                print(f"    Zone {z}: F1={final[key]:.4f}")

    return round_metrics, history


def main():
    import argparse
    ap = argparse.ArgumentParser(description="Flower federated MLP training")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--dataset", type=str, default=None,
                    help="Path to combined features CSV")
    ap.add_argument("--rounds", type=int, default=None,
                    help="Override N_ROUNDS")
    args = ap.parse_args()

    if args.rounds:
        import config
        config.N_ROUNDS = args.rounds

    RESULTS_DIR.mkdir(exist_ok=True)

    metrics, history = run_federated(seed=args.seed, dataset_path=args.dataset)

    # Save metrics
    out = RESULTS_DIR / f"federated_seed{args.seed}.json"
    with open(out, "w") as f:
        json.dump(metrics, f, indent=2)
    print(f"\nMetrics saved to {out}")


if __name__ == "__main__":
    main()
