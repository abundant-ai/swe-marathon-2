"""Adam with distillation; predictions come from a running average of the trained weights."""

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
        self.average = copy.deepcopy(self.network).requires_grad_(False)
        self.seen = torch.zeros(spec.n_outputs, dtype=torch.bool)
        self.before = torch.zeros(spec.n_outputs, dtype=torch.bool)
        self.since = 0

    def observe(self, inputs, labels):
        present = torch.zeros_like(self.seen)
        present[labels.cpu()] = True
        if (present & ~self.seen).any():
            if self.since > 200 and self.seen.any():
                self.earlier = copy.deepcopy(self.network).eval()
                self.before = self.seen.clone()
                self.since = 0
            self.seen |= present
        self.since += 1
        logits = self.network(inputs)
        current = self.seen & ~self.before
        loss = F.cross_entropy(logits.masked_fill(~current, -1e9), labels)
        if self.earlier is not None:
            with torch.no_grad():
                target = self.earlier(inputs)[:, self.before]
            loss = loss + 4.0 * F.kl_div(
                F.log_softmax(logits[:, self.before] / 2, 1),
                F.softmax(target / 2, 1),
                reduction="batchmean",
            )
        self.optimizer.zero_grad(set_to_none=True)
        loss.backward()
        self.optimizer.step()
        with torch.no_grad():
            for slow, fast in zip(self.average.parameters(), self.network.parameters()):
                slow.mul_(0.999).add_(fast, alpha=0.001)

    def predict(self, inputs):
        self.average.eval()
        with torch.no_grad():
            return self.average(inputs).masked_fill(~self.seen, -1e4)

    def save(self, path: Path) -> None:
        torch.save(
            {
                "network": self.network.state_dict(),
                "earlier": None if self.earlier is None else self.earlier.state_dict(),
                "average": self.average.state_dict(),
                "optimizer": self.optimizer.state_dict(),
                "seen": self.seen,
                "before": self.before,
                "since": self.since,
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
        learner.average.load_state_dict(saved["average"])
        learner.optimizer.load_state_dict(saved["optimizer"])
        learner.seen, learner.before = saved["seen"], saved["before"]
        learner.since = saved["since"]
        return learner
