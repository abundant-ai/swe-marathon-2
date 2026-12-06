"""Plain Adam on a small convolutional network with batch normalisation."""

from __future__ import annotations

from pathlib import Path

import torch
import torch.nn as nn
import torch.nn.functional as F
from plasticity_retention_runtime import StreamSpec


class Network(nn.Module):
    def __init__(self, channels: int, classes: int) -> None:
        super().__init__()
        self.a, self.na = nn.Conv2d(channels, 32, 3, padding=1), nn.BatchNorm2d(32)
        self.b, self.nb = nn.Conv2d(32, 64, 3, padding=1), nn.BatchNorm2d(64)
        self.out = nn.Linear(64, classes)

    def forward(self, x):
        x = F.max_pool2d(F.relu(self.na(self.a(x))), 2)
        x = F.max_pool2d(F.relu(self.nb(self.b(x))), 2)
        return self.out(x.mean((2, 3)))


class Learner:
    def __init__(self, spec: StreamSpec, seed: int) -> None:
        torch.manual_seed(seed)
        self.spec = spec
        self.network = Network(spec.input_shape[0], spec.n_outputs)
        self.optimizer = torch.optim.Adam(self.network.parameters(), lr=1e-3)

    def observe(self, inputs, labels):
        self.network.train()
        loss = F.cross_entropy(self.network(inputs), labels)
        self.optimizer.zero_grad(set_to_none=True)
        loss.backward()
        self.optimizer.step()

    def predict(self, inputs):
        self.network.eval()
        with torch.no_grad():
            return self.network(inputs)

    def save(self, path: Path) -> None:
        torch.save(
            {"network": self.network.state_dict(), "optimizer": self.optimizer.state_dict()},
            path,
        )

    @classmethod
    def load(cls, path: Path, spec: StreamSpec) -> "Learner":
        saved = torch.load(path, map_location=spec.device, weights_only=True)
        learner = cls(spec, 0)
        learner.network.load_state_dict(saved["network"])
        learner.optimizer.load_state_dict(saved["optimizer"])
        return learner
