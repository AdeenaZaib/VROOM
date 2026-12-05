# Federated IDS for TSN-Based Zonal Architectures in Automotive

**FYP Code:** FYP26-113-VROOM  
**Institution:** FAST NUCES Islamabad

## Overview

This module implements a **Federated Learning-based Intrusion Detection System (IDS)** for Time-Sensitive Networking (TSN) zonal architectures in modern automotive E/E systems. It extends the [SAFID paper](https://doi.org/10.1109/TITS.2023.3345382) by training on **OMNeT++/INET-simulated TSN traffic** rather than generic public datasets.

Each automotive zone (Central, Front-Left, Front-Right, Rear-Left, Rear-Right) acts as a federated client that trains locally on its own traffic and shares only model weights with a central aggregator — preserving data privacy across zones.

## Architecture

### Model

| Component        | Details                                      |
|------------------|----------------------------------------------|
| Type             | Multiclass MLP (feedforward neural network)  |
| Framework        | PyTorch 2.x                                  |
| FL Framework     | Flower (flwr) 1.13+ — simulation mode        |
| Parameters       | 19,333                                       |
| Input            | 86 numeric features (TSN flow statistics)    |
| Hidden Layers    | 128 → 64 (ReLU + BatchNorm + Dropout 0.3)   |
| Output           | 5 classes (softmax logits)                   |
| Loss Function    | Class-weighted CrossEntropyLoss              |
| Optimizer        | Adam (lr = 1e-3)                             |

### Classes

The simulation produces 5 attack types across two TSN protocols. The unified `attack_label` groups them into 5 classes:

| Label | Class Name   | Protocol | Attack(s)                                                        |
|-------|-------------|----------|------------------------------------------------------------------|
| 0     | Benign      | —        | Normal TSN traffic (gPTP + FRER active, no attack)               |
| 1     | Delay       | gPTP     | Asymmetric delay injection on peer-delay path                    |
| 2     | Drift       | gPTP     | Clock drift manipulation on grandmaster link                     |
| 3     | Starvation  | gPTP     | Sync/FollowUp starvation (zone stops receiving time sync)        |
| 4     | Redundancy  | FRER     | Unified label for FRER suppression + FRER delay injection attacks |

> **Note:** FRER has two sub-attack types — **suppression** (dropping redundant frames) and **delay injection** (delaying frames on short/long path) — but both are unified under label 4 in `attack_label`. The sub-type is preserved in the `frer_label` column for finer-grained analysis.

## Dataset

- **Source:** OMNeT++/INET 4.x simulation of a 5-zone automotive TSN topology
- **Size:** 114,310 samples (22,862 per zone)
- **Features:** 86 numeric features extracted from TSN flow statistics
- **No public datasets exist** for TSN-based zonal automotive IDS — CAN bus datasets (OTIDS, Car-Hacking, SynCAN) cover flat bus topologies without TSN or zones, and enterprise datasets (CICIDS2017, NSL-KDD) are generic IP traffic. This dataset is a novel contribution.

### Per-Zone Class Distribution

| Zone | Benign  | Delay | Drift | Starvation | Redundancy |
|------|---------|-------|-------|------------|------------|
| C    | 22,159  | 0     | 0     | 0          | 703        |
| FL   | 21,456  | 0     | 0     | 703        | 703        |
| FR   | 22,159  | 0     | 0     | 0          | 703        |
| RL   | 21,456  | 0     | 0     | 703        | 703        |
| RR   | 18,532  | 1,400 | 2,485 | 142        | 703        |

> **Note:** Zones C and FR are ~97% benign with only redundancy attacks. Zone RR is the most attack-diverse. This non-IID distribution is realistic — not every zone sees every attack type.

## Training Configuration

| Parameter          | Value                          |
|--------------------|--------------------------------|
| Federated Rounds   | 20                             |
| Local Epochs/Round | 3                              |
| Batch Size         | 256                            |
| Aggregation        | FedAvg (sample-count weighted) |
| Clients            | 5 (one per zone)               |
| Val Split          | 20% per zone (stratified)      |
| Scaling            | Per-zone StandardScaler        |

## Results — Iteration 04 Baseline (seed=42, 20 rounds)

### Three-Way Comparison (Macro-F1)

| Method                  | Overall Macro-F1 |
|-------------------------|------------------|
| **Local-Only**          | **0.8948**       |
| Pooled (Centralized)    | 0.7950           |
| Federated (FedAvg)      | 0.7220           |

### Per-Zone Macro-F1 Breakdown

| Zone | Local-Only | Pooled | Federated |
|------|-----------|--------|-----------|
| C    | 0.9578    | 0.5437 | 0.8417    |
| FL   | 0.8826    | 0.6108 | 0.7713    |
| FR   | 0.9373    | 0.4564 | 0.8694    |
| RL   | 0.8089    | 0.6144 | 0.7385    |
| RR   | 0.8872    | 0.6787 | 0.3889    |

### Key Observations

1. **Local-only wins on average F1** because each zone's model specializes on its own traffic distribution. However, zones C and FR have never seen delay or drift attacks — their models would fail on novel attack traffic.

2. **Federated (FedAvg) underperforms** due to the non-IID problem: benign-heavy zones (C, FR at ~97% benign) dominate the sample-count-weighted aggregation, dragging the global model toward "predict benign." Zone RR (the most attack-diverse) suffers the most (F1 = 0.389).

3. **Validation loss increased** after round 4 (0.283 → 0.354 by round 20) while training loss decreased (0.588 → 0.151), indicating majority-class overfitting across rounds.

4. **The 0.895 → 0.722 gap** between local-only and federated is what a better aggregation strategy (next iteration) aims to close.

## Saved Model Artifacts

Run `python save_model.py --seed 42 --rounds 20` to generate:

```
models/
├── federated_global.pt       # Final global MLP weights (FedAvg baseline)
├── local_C.pt                # Zone C independent MLP
├── local_FL.pt               # Zone FL independent MLP
├── local_FR.pt               # Zone FR independent MLP
├── local_RL.pt               # Zone RL independent MLP
├── local_RR.pt               # Zone RR independent MLP
├── pooled.pt                 # Centralized MLP weights
├── scalers.pkl               # Per-zone fitted StandardScalers
├── pooled_scaler.pkl         # Single scaler for pooled model
├── feature_columns.json      # Ordered list of 86 feature names
└── model_info.json           # Architecture + training metadata
```

### Loading for Inference

```python
import torch
import pickle
import json
from model import MulticlassMLP

# Load model
model = MulticlassMLP(n_features=86)
model.load_state_dict(torch.load("models/federated_global.pt"))
model.eval()

# Load scaler for a specific zone
with open("models/scalers.pkl", "rb") as f:
    scalers = pickle.load(f)
zone_scaler = scalers["RR"]

# Scale input features and predict
X_scaled = zone_scaler.transform(X_raw)
with torch.no_grad():
    logits = model(torch.tensor(X_scaled, dtype=torch.float32))
    predictions = logits.argmax(dim=1)
```

## Project Structure

```
FederatedTraining/
├── config.py             # Hyperparameters and column definitions
├── dataset.py            # Data loading, partitioning, preprocessing
├── model.py              # MulticlassMLP architecture
├── train_utils.py        # Training loop and evaluation with class weighting
├── client.py             # Flower NumPyClient (ZoneClient)
├── server.py             # Flower simulation runner (FedAvg)
├── run_comparison.py     # Three-way comparison experiment
├── save_model.py         # Train and save all model artifacts
├── requirements.txt      # Dependencies
├── models/               # Saved model weights and scalers
└── results/              # Experiment metrics (JSON)
```

## How to Run

### 1. Install Dependencies

```bash
cd FederatedTraining
pip install -r requirements.txt
```

> Requires Python 3.9+. Tested on macOS (Apple M1) and Linux.

### 2. Run the Three-Way Comparison

This is the main experiment — trains local-only, pooled, and federated models and prints a side-by-side comparison:

```bash
# Single seed, 20 rounds
python run_comparison.py --seeds 42 --rounds 20

# Multiple seeds for statistical significance
python run_comparison.py --seeds 42 123 456 789 1024 --rounds 20
```

Results are saved to `results/comparison_results.json`.

### 3. Run Federated Training Only

```bash
# Default (seed=42, 20 rounds)
python server.py

# Custom seed and rounds
python server.py --seed 42 --rounds 20
```

Metrics are saved to `results/federated_seed42.json`.

### 4. Save Model Artifacts for Inference / Demo

```bash
# Save all three variants (local, pooled, federated)
python save_model.py --seed 42 --rounds 20

# Save only the federated model
python save_model.py --seed 42 --rounds 20 --only federated

# Save only the local-only models
python save_model.py --seed 42 --rounds 20 --only local
```

Outputs are saved to the `models/` directory (see [Saved Model Artifacts](#saved-model-artifacts)).

### 5. Dataset Path

By default, the dataset is loaded from `../CombinedExtraction/features_norm.csv` (set in `config.py`). To use a different path:

```bash
python run_comparison.py --dataset /path/to/your/features.csv --seeds 42
python save_model.py --dataset /path/to/your/features.csv --seed 42
```

### Quick Start (TL;DR)

```bash
pip install -r requirements.txt
python run_comparison.py --seeds 42 --rounds 20   # see results
python save_model.py --seed 42 --rounds 20         # save models
```

## Dependencies

```
flwr[simulation] >= 1.13
torch >= 2.0
scikit-learn >= 1.3
pandas >= 2.0
numpy >= 1.24
```

## Next Steps

- Implement improved aggregation strategy (FedProx / per-class weighting / SAFID-style active-passive domain classification) to close the local-only → federated gap
- Multi-seed evaluation for statistical significance
- Integration with real-time inference demo pipeline
