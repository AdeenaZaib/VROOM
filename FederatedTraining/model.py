"""
model.py — MLP for multiclass intrusion detection.

Same architecture as Task 10 (train_detector_v2.py MLP), but in PyTorch
so it works with Flower's weight-exchange protocol.
"""
import torch
import torch.nn as nn

from config import HIDDEN_LAYERS, DROPOUT, USE_BATCHNORM, N_CLASSES


class MulticlassMLP(nn.Module):
    """
    Simple feedforward MLP for tabular IDS features.

    Architecture:
        Input (n_features)
        → [Linear → ReLU → BatchNorm → Dropout] × len(HIDDEN_LAYERS)
        → Linear → n_classes logits
    """

    def __init__(self, n_features, n_classes=N_CLASSES):
        super().__init__()
        layers = []
        in_dim = n_features

        for h_dim in HIDDEN_LAYERS:
            layers.append(nn.Linear(in_dim, h_dim))
            layers.append(nn.ReLU())
            if USE_BATCHNORM:
                layers.append(nn.BatchNorm1d(h_dim))
            layers.append(nn.Dropout(DROPOUT))
            in_dim = h_dim

        layers.append(nn.Linear(in_dim, n_classes))
        self.net = nn.Sequential(*layers)

    def forward(self, x):
        return self.net(x)
