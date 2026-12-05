"""
train_utils.py — Shared training and evaluation functions.

Used by both the Flower client (federated) and the standalone
local-only / pooled baselines.
"""
import numpy as np
import torch
from torch.utils.data import DataLoader
from sklearn.metrics import f1_score, classification_report

from config import BATCH_SIZE, LEARNING_RATE, N_CLASSES, CLASS_NAMES


def train_one_round(model, train_ds, local_epochs=3, lr=LEARNING_RATE):
    """Train the model on train_ds for `local_epochs` epochs."""
    loader = DataLoader(train_ds, batch_size=BATCH_SIZE, shuffle=True,
                        drop_last=False)
    optimizer = torch.optim.Adam(model.parameters(), lr=lr)

    # Class weights for imbalanced data
    all_labels = train_ds.tensors[1].numpy()
    class_counts = np.bincount(all_labels, minlength=N_CLASSES).astype(float)
    class_counts = np.maximum(class_counts, 1.0)  # avoid div-by-zero
    weights = 1.0 / class_counts
    weights = weights / weights.sum() * N_CLASSES  # normalize
    class_weights = torch.tensor(weights, dtype=torch.float32)

    criterion = torch.nn.CrossEntropyLoss(weight=class_weights)

    model.train()
    total_loss = 0.0
    n_batches = 0

    for _ in range(local_epochs):
        for X_batch, y_batch in loader:
            optimizer.zero_grad()
            logits = model(X_batch)
            loss = criterion(logits, y_batch)
            loss.backward()
            optimizer.step()
            total_loss += loss.item()
            n_batches += 1

    return total_loss / max(n_batches, 1)


def evaluate(model, val_ds):
    """
    Evaluate the model on val_ds.
    Returns dict with accuracy, macro_f1, per_class_f1, and loss.
    """
    loader = DataLoader(val_ds, batch_size=512, shuffle=False)
    criterion = torch.nn.CrossEntropyLoss()

    model.eval()
    all_preds = []
    all_labels = []
    total_loss = 0.0
    n_batches = 0

    with torch.no_grad():
        for X_batch, y_batch in loader:
            logits = model(X_batch)
            loss = criterion(logits, y_batch)
            total_loss += loss.item()
            n_batches += 1

            preds = logits.argmax(dim=1)
            all_preds.extend(preds.numpy())
            all_labels.extend(y_batch.numpy())

    all_preds = np.array(all_preds)
    all_labels = np.array(all_labels)

    # Only compute F1 over classes that actually appear in the labels
    present_classes = sorted(set(all_labels))
    accuracy = (all_preds == all_labels).mean()
    macro_f1 = f1_score(all_labels, all_preds, labels=present_classes,
                        average="macro", zero_division=0)

    per_class = {}
    for c in range(N_CLASSES):
        if c in present_classes:
            per_class[CLASS_NAMES[c]] = f1_score(
                all_labels, all_preds, labels=[c],
                average="macro", zero_division=0)

    return {
        "accuracy": float(accuracy),
        "macro_f1": float(macro_f1),
        "loss": total_loss / max(n_batches, 1),
        "per_class_f1": per_class,
        "n_samples": len(all_labels),
    }


def print_evaluation(metrics, label=""):
    """Pretty-print evaluation metrics."""
    print(f"\n{'─'*50}")
    if label:
        print(f"  {label}")
    print(f"  Accuracy:  {metrics['accuracy']:.4f}")
    print(f"  Macro-F1:  {metrics['macro_f1']:.4f}")
    print(f"  Loss:      {metrics['loss']:.4f}")
    print(f"  Samples:   {metrics['n_samples']}")
    if metrics.get("per_class_f1"):
        print(f"  Per-class F1:")
        for cls, f1 in metrics["per_class_f1"].items():
            print(f"    {cls:>12s}: {f1:.4f}")
    print(f"{'─'*50}")
