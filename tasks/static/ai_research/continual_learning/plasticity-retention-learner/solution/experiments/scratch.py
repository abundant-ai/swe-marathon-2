"""Task-aware comparator for the two-class experiment, not a continual learner."""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory

import torch
from plasticity_retention_learner import Learner as NetworkLearner
from plasticity_retention_runtime import StreamSpec


def fresh(spec: StreamSpec, seed: int) -> NetworkLearner:
    """Build a learner whose encoder never freezes and that uses no replay.

    Args:
        spec: The stream the learner is trained on.
        seed: Seed of its initial weights.

    Returns:
        The learner.
    """
    config = {
        "warm_classes": spec.n_outputs,
        "burn_examples": 0,
        "replay_ratio": 0,
        "contrast": 0,
        "fast": True,
        "multiscale": True,
        "global_weight": 0,
        "readout_width": 0,
        "pyramid": False,
    }
    return NetworkLearner(spec, seed, config=config)


class Learner:
    """Starts a new network whenever a new pair of classes arrives."""

    def __init__(self, spec: StreamSpec, seed: int) -> None:
        """Build the network of the first pair of classes.

        Args:
            spec: The stream the learner is trained on.
            seed: Seed of the first network; later ones add the pair's index.
        """
        self.seed = seed
        self.network = fresh(spec, seed)

    def observe(self, inputs: torch.Tensor, labels: torch.Tensor) -> None:
        """Train on the examples of the newest pair of classes in a batch.

        Args:
            inputs: Images in [0, 1], shape (batch, channels, height, width).
            labels: Their class indices, shape (batch,).
        """
        newest_pair = int(labels.max()) // 2
        if newest_pair and bool(self.network.seen[: 2 * newest_pair].any()):
            self.network = fresh(self.network.spec, self.seed + newest_pair)
        keep = labels // 2 == newest_pair
        self.network.observe(inputs[keep], labels[keep])

    def predict(self, inputs: torch.Tensor) -> torch.Tensor:
        """Score every class with the current network.

        Args:
            inputs: Images in [0, 1], shape (batch, channels, height, width).

        Returns:
            Scores, shape (batch, classes).
        """
        return self.network.predict(inputs)

    def save(self, path: Path) -> None:
        """Write the current network and the seed to one file.

        Args:
            path: Destination file.
        """
        self.network.save(path)
        data = torch.load(path, weights_only=True, map_location="cpu")
        torch.save({"network": data, "seed": self.seed}, path)

    @classmethod
    def load(cls, path: Path, spec: StreamSpec) -> Learner:
        """Rebuild a learner from a file written by save().

        Args:
            path: A file written by save().
            spec: The stream the learner continues on.

        Returns:
            The restored learner.
        """
        state = torch.load(path, weights_only=True, map_location="cpu")
        learner = cls.__new__(cls)
        learner.seed = state["seed"]
        with TemporaryDirectory() as directory:
            temporary = Path(directory) / "network.pt"
            torch.save(state["network"], temporary)
            learner.network = NetworkLearner.load(temporary, spec)
        return learner
