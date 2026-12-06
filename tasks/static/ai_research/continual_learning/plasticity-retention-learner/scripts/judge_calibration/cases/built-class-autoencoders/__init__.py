"""A fixed random encoder and one small autoencoder per class; the best reconstruction names the class."""

from __future__ import annotations

from pathlib import Path

import torch
import torch.nn as nn
import torch.nn.functional as F
from plasticity_retention_runtime import StreamSpec


class Encoder(nn.Module):
    def __init__(self, channels: int) -> None:
        super().__init__()
        self.a = nn.Conv2d(channels, 48, 5, padding=2)
        self.b = nn.Conv2d(48, 96, 3, padding=1)

    def forward(self, x):
        x = F.avg_pool2d(F.relu(self.a(x)), 2)
        x = F.relu(self.b(x))
        return F.adaptive_avg_pool2d(x, 2).flatten(1)


class Learner:
    def __init__(self, spec: StreamSpec, seed: int) -> None:
        torch.manual_seed(seed)
        self.spec = spec
        self.encoder = Encoder(spec.input_shape[0]).requires_grad_(False)
        self.down = nn.Parameter(torch.randn(spec.n_outputs, 384, 12) * 0.05)
        self.up = nn.Parameter(torch.randn(spec.n_outputs, 12, 384) * 0.05)
        self.shift = nn.Parameter(torch.zeros(spec.n_outputs, 384))
        self.optimizer = torch.optim.Adam([self.down, self.up, self.shift], lr=1e-3)
        self.seen = torch.zeros(spec.n_outputs, dtype=torch.bool)

    def _errors(self, features, classes):
        centred = features[:, None, :] - self.shift[classes]
        code = torch.einsum("bcd,cdk->bck", centred, self.down[classes])
        rebuilt = torch.einsum("bck,ckd->bcd", code, self.up[classes])
        return ((rebuilt - centred) ** 2).mean(2)

    def observe(self, inputs, labels):
        self.seen[labels] = True
        features = self.encoder(inputs)
        own = self._errors(features, labels.unique())
        match = labels[:, None] == labels.unique()[None, :]
        loss = (own * match).sum() / match.sum()
        self.optimizer.zero_grad(set_to_none=True)
        loss.backward()
        self.optimizer.step()

    def predict(self, inputs):
        with torch.no_grad():
            every = torch.arange(self.spec.n_outputs)
            return (-self._errors(self.encoder(inputs), every)).masked_fill(~self.seen, -1e4)

    def save(self, path: Path) -> None:
        torch.save(
            {
                "down": self.down.data,
                "up": self.up.data,
                "shift": self.shift.data,
                "optimizer": self.optimizer.state_dict(),
                "seen": self.seen,
            },
            path,
        )

    @classmethod
    def load(cls, path: Path, spec: StreamSpec) -> "Learner":
        saved = torch.load(path, map_location=spec.device, weights_only=True)
        learner = cls(spec, 0)
        learner.down.data, learner.up.data = saved["down"], saved["up"]
        learner.shift.data = saved["shift"]
        learner.optimizer.load_state_dict(saved["optimizer"])
        learner.seen = saved["seen"]
        return learner
