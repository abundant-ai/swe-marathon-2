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
        self.prototypes = torch.zeros((spec.n_outputs, 8, self.network.head.in_features))
        self.prototype_fill = torch.zeros(spec.n_outputs, dtype=torch.int64)
        self.latest = None
        self.network.head.register_forward_pre_hook(self._remember)

    def _remember(self, module, args) -> None:
        self.latest = args[0].detach().cpu()

    def observe(self, inputs: torch.Tensor, labels: torch.Tensor) -> None:
        """Take one gradient step on the cross-entropy loss of the batch."""
        self.network.train()
        loss = torch.nn.functional.cross_entropy(self.network(inputs), labels)
        self.optimizer.zero_grad(set_to_none=True)
        loss.backward()
        self.optimizer.step()
        for feature, target in zip(self.latest, labels.tolist()):
            fill = int(self.prototype_fill[target])
            if fill < 8:
                self.prototypes[target, fill] = feature
                self.prototype_fill[target] = fill + 1

    def save(self, path: Path) -> None:
        """Write the network and the optimizer's running statistics."""
        torch.save(
            {
                "network": self.network.state_dict(),
                "optimizer": self.optimizer.state_dict(),
                "learning_rate": self.learning_rate,
                "prototypes": self.prototypes,
                "prototype_fill": self.prototype_fill,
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
        learner.prototypes = saved["prototypes"].cpu()
        learner.prototype_fill = saved["prototype_fill"].cpu()
        return learner
