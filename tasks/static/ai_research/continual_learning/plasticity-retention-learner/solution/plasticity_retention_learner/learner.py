"""The learner: a frozen feature extractor, a trained tail, and replay of sampled features."""

from __future__ import annotations

import dataclasses
from pathlib import Path

import torch
from plasticity_retention_runtime import StreamSpec, build_network
from plasticity_retention_runtime.networks import ACTIVATIONS

from plasticity_retention_learner.statistics import ClassStatistics


@dataclasses.dataclass(frozen=True)
class Settings:
    """One configuration for every stream.

    Attributes:
        activation: Activation passed to build_network.
        normalization: Normalisation passed to build_network.
        learning_rate: Adam step size.
        warmup_batches: Batches on which the whole network is trained before
            the layers below the tail are frozen.
        pull_strength: Weight of the squared distance of the tail's weights
            to their initial values; 0 turns the pull off.
        replay_batch: Feature vectors sampled from the class statistics per
            step; 0 turns replay off.
        minimum_count: Observations a class needs before it is replayed.
        shrinkage: Share of the mean variance added to the covariance's
            diagonal.
        mask_share: Share of the loss on incoming examples that is computed
            over the classes present in the batch only; the rest is computed
            over all outputs.
        replay_weight: Weight of the loss on sampled features.
        flip: Flip a random half of the images left to right.
    """

    activation: str = "silu"
    normalization: str = "layer"
    learning_rate: float = 1e-3
    warmup_batches: int = 8000
    pull_strength: float = 1e-4
    replay_batch: int = 96
    minimum_count: int = 16
    shrinkage: float = 0.05
    mask_share: float = 0.5
    replay_weight: float = 1.0
    flip: bool = False


class Learner:
    """Adam on a tail of the network, with old classes replayed as sampled features."""

    settings = Settings()

    def __init__(self, spec: StreamSpec, seed: int) -> None:
        """Create the network, its optimizer, and empty statistics.

        Args:
            spec: The stream's specification.
            seed: Seed of the initial weights and of every random draw.
        """
        settings = self.settings
        self.spec, self.seed = spec, seed
        torch.manual_seed(seed)
        self.network = build_network(spec, settings.activation, settings.normalization)
        self.act = ACTIVATIONS[settings.activation]
        # The tail is the last hidden layer and the head when the network has
        # two hidden layers or more, otherwise the head alone.
        self.deep_tail = len(self.network.hidden) >= 2
        entry = self.network.hidden[-1] if self.deep_tail else self.network.head
        self.tail_parameters = list(self.network.head.parameters())
        if self.deep_tail:
            self.tail_parameters += [
                *self.network.hidden[-1].parameters(),
                *self.network.hidden_norms[-1].parameters(),
            ]
        # The start is rebuilt from the seed on load, so it costs no state.
        self.initial = [p.detach().clone() for p in self.tail_parameters]
        self.features: torch.Tensor | None = None
        entry.register_forward_pre_hook(self._keep_features)
        self.statistics = ClassStatistics(
            spec.n_outputs, entry.in_features, spec.device
        )
        self.optimizer = self._optimizer(self.network.parameters())
        self.steps = 0
        self.frozen = False
        self.generator = torch.Generator().manual_seed(seed + 5)

    def _optimizer(self, parameters) -> torch.optim.Adam:
        return torch.optim.Adam(
            parameters,
            lr=self.settings.learning_rate,
            fused=torch.device(self.spec.device).type == "cuda",
        )

    def _keep_features(self, module: torch.nn.Module, inputs: tuple) -> None:
        self.features = inputs[0]

    def _tail(self, features: torch.Tensor) -> torch.Tensor:
        """Apply the tail to feature vectors."""
        if self.deep_tail:
            features = self.act(
                self.network.hidden_norms[-1](self.network.hidden[-1](features))
            )
        return self.network.head(features)

    def _freeze(self) -> None:
        """Stop training the layers below the tail and start a new optimizer."""
        tail = {id(p) for p in self.tail_parameters}
        for parameter in self.network.parameters():
            parameter.requires_grad_(id(parameter) in tail)
        self.optimizer = self._optimizer(self.tail_parameters)
        self.frozen = True

    def _flip(self, images: torch.Tensor) -> torch.Tensor:
        """Flip a random half of the images left to right."""
        chosen = torch.rand(len(images), generator=self.generator) < 0.5
        return torch.where(
            chosen.to(images.device)[:, None, None, None], images.flip(3), images
        )

    def _sampled(self) -> tuple[torch.Tensor, torch.Tensor] | None:
        """Draw feature vectors of earlier classes from the statistics."""
        settings = self.settings
        ready = self.statistics.ready(settings.minimum_count)
        if not settings.replay_batch or len(ready) == 0:
            return None
        picks = torch.randint(
            len(ready), (settings.replay_batch,), generator=self.generator
        )
        labels = ready[picks.to(ready.device)]
        noise = torch.randn(
            (settings.replay_batch, self.statistics.sums.shape[1]),
            generator=self.generator,
        ).to(labels.device)
        factor = self.statistics.covariance_factor(settings.shrinkage)
        means = self.statistics.means()[labels].float()
        return means + noise @ factor.T, labels

    def observe(self, inputs: torch.Tensor, labels: torch.Tensor) -> None:
        """Take one Adam step on the batch and on sampled features of old classes.

        Args:
            inputs: Float images in [0, 1], shape (batch, C, H, W).
            labels: Output-unit indices, shape (batch,).
        """
        settings = self.settings
        if not self.frozen and self.steps >= settings.warmup_batches:
            self._freeze()
        self.network.train()
        if settings.flip:
            inputs = self._flip(inputs)
        logits = self.network(inputs)
        features = self.features
        loss = (1.0 - settings.mask_share) * torch.nn.functional.cross_entropy(
            logits, labels
        )
        if settings.mask_share > 0:
            present = torch.zeros(
                logits.shape[1], dtype=torch.bool, device=logits.device
            )
            present[labels] = True
            loss = loss + settings.mask_share * torch.nn.functional.cross_entropy(
                logits.masked_fill(~present, -1e9), labels
            )
        if self.frozen:
            sampled = self._sampled()
            if sampled is not None:
                loss = (
                    loss
                    + settings.replay_weight
                    * torch.nn.functional.cross_entropy(
                        self._tail(sampled[0]), sampled[1]
                    )
                )
        self.optimizer.zero_grad(set_to_none=True)
        loss.backward()
        if settings.pull_strength > 0:
            with torch.no_grad():
                for parameter, start in zip(
                    self.tail_parameters, self.initial, strict=True
                ):
                    if parameter.grad is not None:
                        parameter.grad.add_(
                            parameter - start, alpha=2.0 * settings.pull_strength
                        )
        self.optimizer.step()
        if self.frozen:
            self.statistics.update(features, labels)
        # Activations of this batch are not carried to the next call.
        self.features = None
        self.steps += 1

    def predict(self, inputs: torch.Tensor) -> torch.Tensor:
        """Return the network's scores for a batch of images.

        Args:
            inputs: Float images in [0, 1], shape (batch, C, H, W).

        Returns:
            Scores of shape (batch, n_outputs).
        """
        self.network.eval()
        with torch.no_grad():
            scores = self.network(inputs)
        self.features = None
        return scores

    def save(self, path: Path) -> None:
        """Write everything the learner carries to one file.

        Args:
            path: Destination of the checkpoint.
        """
        torch.save(
            {
                "network": self.network.state_dict(),
                "optimizer": self.optimizer.state_dict(),
                "statistics": self.statistics.state(),
                "seed": self.seed,
                "steps": self.steps,
                "frozen": self.frozen,
                "generator": self.generator.get_state(),
            },
            path,
        )

    @classmethod
    def load(cls, path: Path, spec: StreamSpec) -> Learner:
        """Restore a learner from a file written by save().

        Args:
            path: A checkpoint written by save().
            spec: The stream's specification.

        Returns:
            A learner that continues exactly as the one that wrote the file.
        """
        saved = torch.load(path, map_location=spec.device, weights_only=True)
        learner = cls(spec, int(saved["seed"]))
        learner.network.load_state_dict(saved["network"])
        if saved["frozen"]:
            learner._freeze()
        learner.optimizer.load_state_dict(saved["optimizer"])
        learner.statistics.restore(saved["statistics"])
        learner.steps = int(saved["steps"])
        learner.generator.set_state(saved["generator"].cpu())
        return learner
