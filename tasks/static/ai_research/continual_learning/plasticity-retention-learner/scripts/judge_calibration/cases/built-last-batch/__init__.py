"""A plain Adam learner: the starting point that forgets and loses plasticity."""

from __future__ import annotations

from pathlib import Path

import torch
from plasticity_retention_runtime import StreamSpec, build_network


class Learner:
    """Trains the supplied network with one Adam step per mini-batch."""

    def __init__(
        self, spec: StreamSpec, seed: int, learning_rate: float = 1e-3
    ) -> None:
        """Create the network and its optimizer.

        Args:
            spec: The stream's specification.
            seed: Seed for the network's initial weights.
            learning_rate: Adam step size.
        """
        torch.manual_seed(seed)
        self.spec = spec
        self.learning_rate = learning_rate
        self.network = build_network(spec)
        self.optimizer = torch.optim.Adam(self.network.parameters(), lr=learning_rate)
        self.previous = None

    def observe(self, inputs: torch.Tensor, labels: torch.Tensor) -> None:
        """Take one gradient step on the cross-entropy loss of the batch."""
        current = (inputs.clone(), labels.clone())
        if self.previous is not None:
            inputs = torch.cat((inputs, self.previous[0]))
            labels = torch.cat((labels, self.previous[1]))
        self.previous = current
        self.network.train()
        loss = torch.nn.functional.cross_entropy(self.network(inputs), labels)
        self.optimizer.zero_grad(set_to_none=True)
        loss.backward()
        self.optimizer.step()

    def save(self, path: Path) -> None:
        """Write the network and the optimizer's running statistics."""
        torch.save(
            {
                "network": self.network.state_dict(),
                "optimizer": self.optimizer.state_dict(),
                "learning_rate": self.learning_rate,
                "previous": self.previous,
            },
            path,
        )

    @classmethod
    def load(cls, path: Path, spec: StreamSpec) -> Learner:
        """Restore a learner from a file written by save()."""
        saved = torch.load(path, map_location=spec.device, weights_only=True)
        learner = cls(spec, seed=0, learning_rate=saved["learning_rate"])
        learner.network.load_state_dict(saved["network"])
        learner.optimizer.load_state_dict(saved["optimizer"])
        learner.previous = saved["previous"]
        return learner
