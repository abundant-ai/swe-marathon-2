"""Two published methods written against the learner contract, for comparison.

Deep streaming LDA (Hayes and Kanan, CVPR Workshops 2020) keeps a running
mean per class and one shared covariance of the features under the output
layer and sets the output layer in closed form. UPGD-W (Elsayed and Mahmood,
ICLR 2024) is a gradient step with weight decay and noise, both scaled down
for weights with high utility.

Streaming LDA keeps class statistics, which the learner itself may not; it
is here to show what those statistics are worth.
"""

from __future__ import annotations

from pathlib import Path

import torch
from class_statistics import ClassStatistics
from plasticity_retention_runtime import StreamSpec, build_network


class StreamingLDA:
    """Deep streaming LDA on features frozen after a base phase."""

    base_batches = 300
    shrinkage = 1e-4
    learning_rate = 1e-3

    def __init__(self, spec: StreamSpec, seed: int) -> None:
        """Create the network, the base-phase optimizer, and empty statistics.

        Args:
            spec: The stream's specification.
            seed: Seed of the initial weights.
        """
        self.spec, self.seed = spec, seed
        torch.manual_seed(seed)
        self.network = build_network(spec, "silu", "layer")
        self.features: torch.Tensor | None = None
        self.network.head.register_forward_pre_hook(self._keep_features)
        self.statistics = ClassStatistics(
            spec.n_outputs, self.network.head.in_features, spec.device
        )
        self.optimizer = torch.optim.Adam(
            self.network.parameters(), lr=self.learning_rate
        )
        self.steps = 0

    def _keep_features(self, module: torch.nn.Module, inputs: tuple) -> None:
        self.features = inputs[0]

    def _set_head(self) -> None:
        """Write the LDA solution into the output layer."""
        statistics = self.statistics
        means = statistics.means()
        within = statistics.scatter - (means * statistics.counts[:, None]).T @ means
        covariance = within / (statistics.counts.sum() - 1.0).clamp_min(1.0)
        eye = torch.eye(len(covariance), dtype=torch.float64, device=means.device)
        shrunk = (1.0 - self.shrinkage) * covariance + self.shrinkage * eye
        weights = torch.linalg.solve(shrunk, means.T).T
        bias = -0.5 * (weights * means).sum(1)
        bias[statistics.counts == 0] = -1e4
        with torch.no_grad():
            self.network.head.weight.copy_(weights.float())
            self.network.head.bias.copy_(bias.float())

    def observe(self, inputs: torch.Tensor, labels: torch.Tensor) -> None:
        """Train the whole network in the base phase, then update the LDA head.

        Args:
            inputs: Float images in [0, 1], shape (batch, C, H, W).
            labels: Output-unit indices, shape (batch,).
        """
        if self.steps < self.base_batches:
            self.network.train()
            loss = torch.nn.functional.cross_entropy(self.network(inputs), labels)
            self.optimizer.zero_grad(set_to_none=True)
            loss.backward()
            self.optimizer.step()
        else:
            self.network.eval()
            with torch.no_grad():
                self.network(inputs)
            self.statistics.update(self.features, labels)
            self._set_head()
        self.steps += 1

    def predict(self, inputs: torch.Tensor) -> torch.Tensor:
        """Return the network's scores, one row of n_outputs per input."""
        self.network.eval()
        with torch.no_grad():
            return self.network(inputs)

    def save(self, path: Path) -> None:
        """Write the network, the statistics, and the step count.

        Args:
            path: Destination of the checkpoint.
        """
        torch.save(
            {
                "network": self.network.state_dict(),
                "optimizer": self.optimizer.state_dict()
                if self.steps < self.base_batches
                else None,
                "statistics": self.statistics.state(),
                "seed": self.seed,
                "steps": self.steps,
            },
            path,
        )

    @classmethod
    def load(cls, path: Path, spec: StreamSpec) -> StreamingLDA:
        """Restore a learner from a file written by save().

        Args:
            path: A checkpoint written by save().
            spec: The stream's specification.

        Returns:
            A learner that continues as the one that wrote the file.
        """
        saved = torch.load(path, map_location=spec.device, weights_only=True)
        learner = cls(spec, int(saved["seed"]))
        learner.network.load_state_dict(saved["network"])
        if saved["optimizer"] is not None:
            learner.optimizer.load_state_dict(saved["optimizer"])
        learner.statistics.restore(saved["statistics"])
        learner.steps = int(saved["steps"])
        return learner


class LongBaseLDA(StreamingLDA):
    """Deep streaming LDA with a base phase of most of the first task."""

    base_batches = 1200


class UPGD:
    """UPGD-W with first-order global utility, as in the authors' code."""

    learning_rate = 0.01
    weight_decay = 0.001
    noise = 0.001
    utility_decay = 0.999

    def __init__(self, spec: StreamSpec, seed: int) -> None:
        """Create the network and zero utility traces.

        Args:
            spec: The stream's specification.
            seed: Seed of the initial weights and of the noise.
        """
        self.spec, self.seed = spec, seed
        torch.manual_seed(seed)
        self.network = build_network(spec)
        self.utility = [torch.zeros_like(p) for p in self.network.parameters()]
        self.steps = 0
        self.generator = torch.Generator(device=spec.device).manual_seed(seed + 5)

    def observe(self, inputs: torch.Tensor, labels: torch.Tensor) -> None:
        """Take one utility-gated, perturbed gradient step.

        Args:
            inputs: Float images in [0, 1], shape (batch, C, H, W).
            labels: Output-unit indices, shape (batch,).
        """
        self.network.train()
        loss = torch.nn.functional.cross_entropy(self.network(inputs), labels)
        self.network.zero_grad(set_to_none=True)
        loss.backward()
        self.steps += 1
        correction = 1.0 - self.utility_decay**self.steps
        with torch.no_grad():
            parameters = list(self.network.parameters())
            for trace, parameter in zip(self.utility, parameters, strict=True):
                trace.mul_(self.utility_decay).add_(
                    -parameter.grad * parameter, alpha=1.0 - self.utility_decay
                )
            largest = max(float(trace.max()) for trace in self.utility)
            largest = largest if largest > 0 else 1.0
            for trace, parameter in zip(self.utility, parameters, strict=True):
                scaled = torch.sigmoid(trace / correction / largest)
                noise = self.noise * torch.randn(
                    parameter.shape, generator=self.generator, device=parameter.device
                )
                parameter.mul_(1.0 - self.learning_rate * self.weight_decay).add_(
                    (parameter.grad + noise) * (1.0 - scaled),
                    alpha=-2.0 * self.learning_rate,
                )

    def predict(self, inputs: torch.Tensor) -> torch.Tensor:
        """Return the network's scores, one row of n_outputs per input."""
        self.network.eval()
        with torch.no_grad():
            return self.network(inputs)

    def save(self, path: Path) -> None:
        """Write the network, the utility traces, and the random state.

        Args:
            path: Destination of the checkpoint.
        """
        torch.save(
            {
                "network": self.network.state_dict(),
                "utility": self.utility,
                "seed": self.seed,
                "steps": self.steps,
                "generator": self.generator.get_state(),
            },
            path,
        )

    @classmethod
    def load(cls, path: Path, spec: StreamSpec) -> UPGD:
        """Restore a learner from a file written by save().

        Args:
            path: A checkpoint written by save().
            spec: The stream's specification.

        Returns:
            A learner that continues as the one that wrote the file.
        """
        saved = torch.load(path, map_location=spec.device, weights_only=True)
        learner = cls(spec, int(saved["seed"]))
        learner.network.load_state_dict(saved["network"])
        learner.utility = list(saved["utility"])
        learner.steps = int(saved["steps"])
        learner.generator.set_state(saved["generator"])
        return learner


PUBLISHED = {
    "streaming_lda": StreamingLDA,
    "streaming_lda_long_base": LongBaseLDA,
    "upgd": UPGD,
}
