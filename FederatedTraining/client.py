"""
client.py — Flower client for one zone.

Each zone is a separate Flower client. It trains on its own partition
of the dataset and sends updated weights back to the server.
"""
import torch
from collections import OrderedDict

import flwr as fl

from model import MulticlassMLP
from train_utils import train_one_round, evaluate
from dataset import prepare_zone_datasets
from config import LOCAL_EPOCHS, LEARNING_RATE


class ZoneClient(fl.client.NumPyClient):
    """Flower client representing one automotive zone's local IDS."""

    def __init__(self, zone, zone_df, feat_cols, seed=42):
        self.zone = zone
        self.n_features = len(feat_cols)
        self.model = MulticlassMLP(self.n_features)
        self.train_ds, self.val_ds, self.scaler, self.n_train = \
            prepare_zone_datasets(zone_df, feat_cols, seed=seed)

    def get_parameters(self, config):
        """Return model weights as a list of numpy arrays."""
        return [val.cpu().numpy()
                for val in self.model.state_dict().values()]

    def set_parameters(self, parameters):
        """Replace local model weights with the global model's weights."""
        params_dict = zip(self.model.state_dict().keys(), parameters)
        state_dict = OrderedDict(
            {k: torch.tensor(v) for k, v in params_dict}
        )
        self.model.load_state_dict(state_dict, strict=True)

    def fit(self, parameters, config):
        """Receive global weights → train locally → return updated weights."""
        self.set_parameters(parameters)
        epochs = config.get("local_epochs", LOCAL_EPOCHS)
        avg_loss = train_one_round(
            self.model, self.train_ds,
            local_epochs=epochs, lr=LEARNING_RATE,
        )
        # Return: (updated weights, number of training samples, metrics dict)
        # The n_train is used by FedAvg for weighted averaging
        return self.get_parameters({}), self.n_train, {"train_loss": avg_loss}

    def evaluate(self, parameters, config):
        """Evaluate the global model on this zone's local validation set."""
        self.set_parameters(parameters)
        metrics = evaluate(self.model, self.val_ds)
        # Flower expects: (loss, num_examples, metrics_dict)
        return metrics["loss"], metrics["n_samples"], {
            "accuracy": metrics["accuracy"],
            "macro_f1": metrics["macro_f1"],
            "zone": self.zone,
        }
