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
        self.class_sums = torch.zeros((spec.n_outputs, *spec.input_shape), dtype=torch.float64)
        self.class_counts = torch.zeros(spec.n_outputs, dtype=torch.float64)

    def observe(self, inputs: torch.Tensor, labels: torch.Tensor) -> None:
        """Take one gradient step on the cross-entropy loss of the batch."""
        self.class_sums.index_add_(0, labels.cpu(), inputs.detach().double().cpu())
        self.class_counts.index_add_(0, labels.cpu(), torch.ones(len(labels), dtype=torch.float64))
        seen = torch.nonzero(self.class_counts > 32).flatten()
        if len(seen):
            pick = seen[torch.randint(len(seen), (16,))]
            centres = (self.class_sums[pick] / self.class_counts[pick][:, None, None, None]).float()
            inputs = torch.cat((inputs, centres.to(inputs.device)))
            labels = torch.cat((labels, pick.to(labels.device)))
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
                "class_sums": self.class_sums,
                "class_counts": self.class_counts,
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
        learner.class_sums = saved["class_sums"].cpu()
        learner.class_counts = saved["class_counts"].cpu()
        return learner
