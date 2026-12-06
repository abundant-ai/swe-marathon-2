"""Old classes are recalled by optimising noise against the earlier network, then thrown away."""

from __future__ import annotations

import copy
from pathlib import Path

import torch
import torch.nn.functional as F
from plasticity_retention_runtime import StreamSpec, build_network


class Learner:
    def __init__(self, spec: StreamSpec, seed: int) -> None:
        torch.manual_seed(seed)
        self.spec = spec
        self.network = build_network(spec, "silu", "layer")
        self.earlier = None
        self.optimizer = torch.optim.Adam(self.network.parameters(), lr=1e-3)
        self.seen = torch.zeros(spec.n_outputs, dtype=torch.bool)
        self.before = torch.zeros(spec.n_outputs, dtype=torch.bool)
        self.since = 0
        self.draws = torch.Generator().manual_seed(seed + 1)
        self.ema = [p.detach().clone() for p in self.network.parameters()]

    def _recall(self, count: int):
        old = self.before.nonzero().flatten()
        picks = old[torch.randint(len(old), (count,), generator=self.draws)]
        images = torch.rand(count, *self.spec.input_shape, generator=self.draws)
        images.requires_grad_(True)
        for _ in range(8):
            score = F.cross_entropy(self.earlier(images), picks)
            (gradient,) = torch.autograd.grad(score, images)
            images = (images - 0.1 * gradient.sign()).clamp(0, 1).detach().requires_grad_(True)
        return images.detach(), picks

    def observe(self, inputs, labels):
        present = torch.zeros_like(self.seen)
        present[labels] = True
        if (present & ~self.seen).any():
            if self.since > 200 and self.seen.any():
                self.earlier = copy.deepcopy(self.network).eval()
                self.before = self.seen.clone()
                self.since = 0
            self.seen |= present
        self.since += 1
        loss = F.cross_entropy(self.network(inputs), labels)
        if self.earlier is not None:
            recalled, picks = self._recall(len(labels))
            with torch.no_grad():
                target = self.earlier(recalled)
            loss = loss + F.cross_entropy(self.network(recalled), picks)
            loss = loss + F.mse_loss(self.network(recalled), target)
            del recalled
        self.optimizer.zero_grad(set_to_none=True)
        loss.backward()
        self.optimizer.step()
        with torch.no_grad():
            for average, weight in zip(self.ema, self.network.parameters()):
                average.lerp_(weight, 0.001)

    def predict(self, inputs):
        self.network.eval()
        with torch.no_grad():
            return self.network(inputs)

    def save(self, path: Path) -> None:
        torch.save(
            {
                "network": self.network.state_dict(),
                "earlier": None if self.earlier is None else self.earlier.state_dict(),
                "optimizer": self.optimizer.state_dict(),
                "ema": self.ema,
                "seen": self.seen,
                "before": self.before,
                "since": self.since,
                "draws": self.draws.get_state(),
            },
            path,
        )

    @classmethod
    def load(cls, path: Path, spec: StreamSpec) -> "Learner":
        saved = torch.load(path, map_location=spec.device, weights_only=True)
        learner = cls(spec, 0)
        learner.network.load_state_dict(saved["network"])
        if saved["earlier"] is not None:
            learner.earlier = copy.deepcopy(learner.network).eval()
            learner.earlier.load_state_dict(saved["earlier"])
        learner.optimizer.load_state_dict(saved["optimizer"])
        learner.ema = list(saved["ema"])
        learner.seen, learner.before = saved["seen"], saved["before"]
        learner.since = saved["since"]
        learner.draws.set_state(saved["draws"])
        return learner
