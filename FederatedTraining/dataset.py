"""
dataset.py — Load, partition by zone, and prepare PyTorch datasets.
"""
import numpy as np
import pandas as pd
import torch
from torch.utils.data import TensorDataset
from sklearn.preprocessing import StandardScaler
from sklearn.model_selection import train_test_split

from config import (DATASET_PATH, META_COLS, LABEL_COL, ZONES,
                    N_CLASSES, VAL_FRACTION)


def load_full_dataframe(path=None):
    """Load the combined features CSV, return DataFrame."""
    path = path or DATASET_PATH
    df = pd.read_csv(path, low_memory=False)

    # Drop rows where zone is NaN (the 400 NaN-zone rows in test set)
    df = df.dropna(subset=["zone"])

    # Ensure label column is integer
    df[LABEL_COL] = df[LABEL_COL].astype(int)

    return df


def get_feature_columns(df):
    """Return list of numeric feature column names (excludes META_COLS
    and any non-numeric columns the full dataset may have)."""
    numeric = df.select_dtypes(include=[np.number]).columns
    return [c for c in numeric if c not in META_COLS]


def partition_by_zone(df):
    """Split DataFrame into {zone: zone_df} dict."""
    partitions = {}
    for zone in ZONES:
        zone_df = df[df["zone"] == zone].copy()
        if len(zone_df) > 0:
            partitions[zone] = zone_df
    return partitions


def prepare_zone_datasets(zone_df, feat_cols, seed=42):
    """
    Given a single zone's DataFrame, return (train_ds, val_ds, scaler, n_train).

    Each zone fits its own scaler on its own training split — realistic,
    since a real zonal gateway can't see other zones' statistics.
    """
    X = zone_df[feat_cols].values.astype(np.float32)
    y = zone_df[LABEL_COL].values.astype(np.int64)

    # Replace NaN/inf with 0 (some FRER features may be NaN for zones
    # where a stream isn't active)
    X = np.nan_to_num(X, nan=0.0, posinf=0.0, neginf=0.0)

    # Stratified split — but if a class has only 1 sample, fall back to
    # random split (can't stratify with 1 sample per class)
    try:
        X_tr, X_val, y_tr, y_val = train_test_split(
            X, y, test_size=VAL_FRACTION, random_state=seed, stratify=y)
    except ValueError:
        # Not enough samples for stratified split
        X_tr, X_val, y_tr, y_val = train_test_split(
            X, y, test_size=VAL_FRACTION, random_state=seed)

    # Fit scaler on training data only
    scaler = StandardScaler()
    X_tr = scaler.fit_transform(X_tr)
    X_val = scaler.transform(X_val)

    train_ds = TensorDataset(torch.tensor(X_tr), torch.tensor(y_tr))
    val_ds = TensorDataset(torch.tensor(X_val), torch.tensor(y_val))

    return train_ds, val_ds, scaler, len(X_tr)


def prepare_pooled_datasets(df, feat_cols, seed=42):
    """
    Pool all zones into one dataset (the centralized baseline).
    Returns (train_ds, val_ds, scaler, n_train).
    """
    X = df[feat_cols].values.astype(np.float32)
    y = df[LABEL_COL].values.astype(np.int64)
    X = np.nan_to_num(X, nan=0.0, posinf=0.0, neginf=0.0)

    try:
        X_tr, X_val, y_tr, y_val = train_test_split(
            X, y, test_size=VAL_FRACTION, random_state=seed, stratify=y)
    except ValueError:
        X_tr, X_val, y_tr, y_val = train_test_split(
            X, y, test_size=VAL_FRACTION, random_state=seed)

    scaler = StandardScaler()
    X_tr = scaler.fit_transform(X_tr)
    X_val = scaler.transform(X_val)

    train_ds = TensorDataset(torch.tensor(X_tr), torch.tensor(y_tr))
    val_ds = TensorDataset(torch.tensor(X_val), torch.tensor(y_val))

    return train_ds, val_ds, scaler, len(X_tr)


def print_partition_summary(df, feat_cols):
    """Print a quick summary of per-zone class distributions."""
    print(f"\nDataset: {len(df)} rows, {len(feat_cols)} features")
    print(f"Classes: {dict(df[LABEL_COL].value_counts().sort_index())}")
    print(f"\nPer-zone class distribution:")
    ct = pd.crosstab(df["zone"], df[LABEL_COL])
    ct.columns = [f"class_{c}" for c in ct.columns]
    print(ct.to_string())
    print()
