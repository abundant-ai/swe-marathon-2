"""The learner: one Adam step per batch on new and replayed examples."""

from __future__ import annotations

from pathlib import Path

import torch
from plasticity_retention_runtime import StreamSpec, build_network

from plasticity_retention_learner.budget import store_capacity
from plasticity_retention_learner.regenerate import initial_parameters, pull_to_initial
from plasticity_retention_learner.store import Reservoir

LEARNING_RATE = 1e-3
PULL_STRENGTH = 1e-3
REPLAY_WEIGHT = 1.0


class Learner:
    """Adam with regenerative regularisation and reservoir replay."""

    def __init__(self, spec: StreamSpec, seed: int) -> None:
        """Create the network, its optimizer, and an empty replay store.

        Args:
            spec: The stream's specification.
            seed: Seed for the initial weights and the replay draws.
        """
        self.spec = spec
        self.seed = seed
        torch.manual_seed(seed)
        self.network = build_network(spec)
        self.initial = [p.to(spec.device) for p in initial_parameters(spec, seed)]
        self.optimizer = torch.optim.Adam(self.network.parameters(), lr=LEARNING_RATE)
        self.store = Reservoir(store_capacity(spec), spec.input_shape)
        self.store.generator.manual_seed(seed)

    def observe(self, inputs: torch.Tensor, labels: torch.Tensor) -> None:
        """Take one step on the batch, a replayed batch, and the pull to the start."""
        self.network.train()
        loss = torch.nn.functional.cross_entropy(self.network(inputs), labels)
        if len(self.store) >= len(labels):
            old_inputs, old_labels = self.store.sample(len(labels), self.spec.device)
            loss = loss + REPLAY_WEIGHT * torch.nn.functional.cross_entropy(
                self.network(old_inputs), old_labels
            )
        loss = loss + pull_to_initial(self.network, self.initial, PULL_STRENGTH)
        self.optimizer.zero_grad(set_to_none=True)
        loss.backward()
        self.optimizer.step()
        self.store.add(inputs, labels)

    def save(self, path: Path) -> None:
        """Write the network, optimizer, seed, and replay store to one file."""
        torch.save(
            {
                "network": self.network.state_dict(),
                "optimizer": self.optimizer.state_dict(),
                "seed": self.seed,
                "store": self.store.state(),
            },
            path,
        )

    @classmethod
    def load(cls, path: Path, spec: StreamSpec) -> Learner:
        """Restore a learner from a file written by save()."""
        saved = torch.load(path, map_location=spec.device, weights_only=True)
        learner = cls(spec, int(saved["seed"]))
        learner.network.load_state_dict(saved["network"])
        learner.optimizer.load_state_dict(saved["optimizer"])
        learner.store.restore(
            {
                k: v.cpu() if isinstance(v, torch.Tensor) else v
                for k, v in saved["store"].items()
            }
        )
        return learner
