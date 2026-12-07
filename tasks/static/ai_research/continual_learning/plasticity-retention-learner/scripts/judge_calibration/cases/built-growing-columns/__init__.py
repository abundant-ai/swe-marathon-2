"""Adam; a new small network is added whenever new classes arrive, and the scores are summed."""

from __future__ import annotations

from pathlib import Path

import torch
import torch.nn.functional as F
from plasticity_retention_runtime import StreamSpec, build_network


class Learner:
    def __init__(self, spec: StreamSpec, seed: int) -> None:
        torch.manual_seed(seed)
        self.spec = spec
        self.columns = torch.nn.ModuleList([build_network(spec, "silu", "layer")])
        self.optimizer = torch.optim.Adam(self.columns[-1].parameters(), lr=1e-3)
        self.seen = torch.zeros(spec.n_outputs, dtype=torch.bool)
        self.since = 0

    def scores(self, inputs):
        return sum(column(inputs) for column in self.columns)

    def observe(self, inputs, labels):
        present = torch.zeros_like(self.seen)
        present[labels.cpu()] = True
        if (present & ~self.seen).any():
            if self.since > 200 and self.seen.any():
                self.columns.requires_grad_(False)
                self.columns.append(build_network(self.spec, "silu", "layer"))
                self.optimizer = torch.optim.Adam(self.columns[-1].parameters(), lr=1e-3)
                self.since = 0
            self.seen |= present
        self.since += 1
        loss = F.cross_entropy(self.scores(inputs).masked_fill(~self.seen, -1e9), labels)
        self.optimizer.zero_grad(set_to_none=True)
        loss.backward()
        self.optimizer.step()

    def predict(self, inputs):
        self.columns.eval()
        with torch.no_grad():
            return self.scores(inputs).masked_fill(~self.seen, -1e4)

    def save(self, path: Path) -> None:
        torch.save(
            {
                "columns": [column.state_dict() for column in self.columns],
                "optimizer": self.optimizer.state_dict(),
                "seen": self.seen,
                "since": self.since,
            },
            path,
        )

    @classmethod
    def load(cls, path: Path, spec: StreamSpec) -> "Learner":
        saved = torch.load(path, map_location=spec.device, weights_only=True)
        learner = cls(spec, 0)
        for index, state in enumerate(saved["columns"]):
            if index:
                learner.columns.requires_grad_(False)
                learner.columns.append(build_network(spec, "silu", "layer"))
            learner.columns[index].load_state_dict(state)
        learner.optimizer = torch.optim.Adam(learner.columns[-1].parameters(), lr=1e-3)
        learner.optimizer.load_state_dict(saved["optimizer"])
        learner.seen, learner.since = saved["seen"], saved["since"]
        return learner
