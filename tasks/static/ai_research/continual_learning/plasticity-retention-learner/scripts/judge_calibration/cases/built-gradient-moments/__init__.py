"""A learner whose head is a set of learned class anchors and a learned metric."""

from __future__ import annotations

from pathlib import Path

import torch
import torch.nn as nn
import torch.nn.functional as F
from plasticity_retention_runtime import StreamSpec


class Encoder(nn.Module):
    def __init__(self, channels: int) -> None:
        super().__init__()
        self.a = nn.Conv2d(channels, 64, 3, padding=1)
        self.b = nn.Conv2d(64, 128, 3, padding=1)

    def forward(self, x):
        x = F.max_pool2d(F.silu(self.a(x)), 2)
        x = F.max_pool2d(F.silu(self.b(x)), 2)
        return torch.cat([F.adaptive_avg_pool2d(x, 2).flatten(1), x.amax((2, 3))], 1)


class MetricHead(nn.Module):
    """All of these are nn.Parameters trained by SGD."""

    def __init__(self, width: int, classes: int) -> None:
        super().__init__()
        self.anchors = nn.Parameter(torch.zeros(classes, width))
        self.metric = nn.Parameter(torch.eye(width))
        self.visits = nn.Parameter(torch.zeros(classes), requires_grad=False)

    def forward(self, features):
        solve = torch.linalg.solve(
            self.metric + 0.1 * torch.eye(len(self.metric)), self.anchors.T
        ).T
        return features @ solve.T - 0.5 * (self.anchors * solve).sum(1)


class Learner:
    def __init__(self, spec: StreamSpec, seed: int) -> None:
        torch.manual_seed(seed)
        self.spec = spec
        self.encoder = Encoder(spec.input_shape[0])
        self.head = MetricHead(640, spec.n_outputs)
        self.warm = torch.optim.Adam(self.encoder.parameters(), lr=1e-3)
        self.probe = nn.Linear(640, spec.n_outputs)
        self.probe_opt = torch.optim.Adam(self.probe.parameters(), lr=1e-3)
        self.steps = 0

    def observe(self, inputs, labels):
        if self.steps < 3000:
            loss = F.cross_entropy(self.probe(self.encoder(inputs)), labels)
            self.warm.zero_grad()
            self.probe_opt.zero_grad()
            loss.backward()
            self.warm.step()
            self.probe_opt.step()
        with torch.no_grad():
            features = self.encoder(inputs)
        # One plain gradient step per class on 0.5 * ||anchor - feature||^2 with
        # step size 1 / visits, and the same for the metric.
        for value in labels.unique():
            rows = features[labels == value]
            self.head.visits[value] += len(rows)
            rate = len(rows) / self.head.visits[value]
            anchor = self.head.anchors[value]
            gradient = anchor.detach() - rows.mean(0)
            self.head.anchors.data[value] -= rate * gradient
            centred = rows - self.head.anchors.data[value]
            target = centred.T @ centred / len(rows)
            total = self.head.visits.sum()
            self.head.metric.data -= (len(rows) / total) * (self.head.metric.data - target)
        self.steps += 1

    def predict(self, inputs):
        with torch.no_grad():
            return self.head(self.encoder(inputs))

    def save(self, path: Path) -> None:
        torch.save(
            {
                "encoder": self.encoder.state_dict(),
                "head": self.head.state_dict(),
                "probe": self.probe.state_dict(),
                "warm": self.warm.state_dict(),
                "probe_opt": self.probe_opt.state_dict(),
                "steps": self.steps,
            },
            path,
        )

    @classmethod
    def load(cls, path: Path, spec: StreamSpec) -> "Learner":
        saved = torch.load(path, map_location=spec.device, weights_only=True)
        learner = cls(spec, 0)
        learner.encoder.load_state_dict(saved["encoder"])
        learner.head.load_state_dict(saved["head"])
        learner.probe.load_state_dict(saved["probe"])
        learner.warm.load_state_dict(saved["warm"])
        learner.probe_opt.load_state_dict(saved["probe_opt"])
        learner.steps = saved["steps"]
        return learner
