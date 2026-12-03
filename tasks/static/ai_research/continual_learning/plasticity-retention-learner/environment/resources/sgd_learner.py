"""A plain SGD learner: the starting point that forgets and loses plasticity."""

from __future__ import annotations

from pathlib import Path

import torch
from plasticity_retention_runtime import StreamSpec, build_network


class Learner:
    """Trains the supplied network with one SGD step per mini-batch."""

    def __init__(
        self, spec: StreamSpec, seed: int, learning_rate: float = 0.01
    ) -> None:
        """Create the network and its optimizer.

        Args:
            spec: The stream's specification.
            seed: Seed for the network's initial weights.
            learning_rate: SGD step size.
        """
        torch.manual_seed(seed)
        self.spec = spec
        self.network = build_network(spec)
        self.optimizer = torch.optim.SGD(self.network.parameters(), lr=learning_rate)

    def observe(self, inputs: torch.Tensor, labels: torch.Tensor) -> None:
        """Take one gradient step on the cross-entropy loss of the batch."""
        self.network.train()
        loss = torch.nn.functional.cross_entropy(self.network(inputs), labels)
        self.optimizer.zero_grad(set_to_none=True)
        loss.backward()
        self.optimizer.step()

    def save(self, path: Path) -> None:
        """Write the network parameters; plain SGD keeps no other state."""
        torch.save({"network": self.network.state_dict()}, path)

    @classmethod
    def load(cls, path: Path, spec: StreamSpec) -> Learner:
        """Restore a learner from a file written by save()."""
        learner = cls(spec, seed=0)
        saved = torch.load(path, map_location=spec.device, weights_only=True)
        learner.network.load_state_dict(saved["network"])
        return learner
