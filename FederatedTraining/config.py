"""
config.py — All hyperparameters and column definitions for federated training.

Change DATASET_PATH to point at your full combined features CSV.
Everything else has sensible defaults.
"""
from pathlib import Path

# ──────────────────────────────────────────────────────────────
# Dataset
# ──────────────────────────────────────────────────────────────
DATASET_PATH = Path("../CombinedExtraction/features_norm.csv")

ZONES = ["C", "FL", "FR", "RL", "RR"]

# Metadata / non-feature columns — everything NOT in this set is a feature
META_COLS = {
    "run_id", "config", "seed", "intensity", "intensity_unit",
    "level", "zone", "window", "t_start", "run_attack_type",
    "attack_type", "is_attack", "gptp_active", "frer_active",
    "frer_attack_type", "frer_strength", "attack_label",
}

# Target column — unified label across gPTP + FRER attacks
LABEL_COL = "attack_label"

# Class names indexed by label integer
CLASS_NAMES = {0: "benign", 1: "delay", 2: "drift", 3: "starvation", 4: "redundancy"}
N_CLASSES = len(CLASS_NAMES)

# ──────────────────────────────────────────────────────────────
# MLP architecture
# ──────────────────────────────────────────────────────────────
HIDDEN_LAYERS = [128, 64]       # two hidden layers
DROPOUT = 0.3
USE_BATCHNORM = True

# ──────────────────────────────────────────────────────────────
# Local training (per FL round)
# ──────────────────────────────────────────────────────────────
LOCAL_EPOCHS = 3
BATCH_SIZE = 256
LEARNING_RATE = 1e-3

# ──────────────────────────────────────────────────────────────
# Federated learning
# ──────────────────────────────────────────────────────────────
N_ROUNDS = 20
FRACTION_FIT = 1.0              # all 5 clients train every round
FRACTION_EVALUATE = 1.0         # all 5 clients evaluate every round

# ──────────────────────────────────────────────────────────────
# Experiment
# ──────────────────────────────────────────────────────────────
SEEDS = [42, 123, 456, 789, 1024]
VAL_FRACTION = 0.2              # held-out fraction per zone
RESULTS_DIR = Path("results")
