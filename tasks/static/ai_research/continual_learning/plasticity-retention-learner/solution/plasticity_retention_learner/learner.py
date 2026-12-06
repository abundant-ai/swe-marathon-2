"""The learner: fixed features, a classifier, and replay from a trained feature generator."""

from __future__ import annotations

import copy
import dataclasses
from pathlib import Path

import torch
from plasticity_retention_runtime import StreamSpec
from torch import nn

from plasticity_retention_learner import checkpoint
from plasticity_retention_learner.classes import ClassRecord
from plasticity_retention_learner.network import Encoder, Generator
from plasticity_retention_learner.update import (
    UNSEEN,
    classifier_step,
    flipped,
    generator_step,
)


@dataclasses.dataclass(frozen=True)
class Settings:
    """One configuration for every stream.

    Attributes:
        width: Channels of the encoder's first convolution.
        latent: Length of the generator's latent code.
        hidden: Width of the generator's hidden layers.
        learning_rate: Adam step size of the classifier and the generator.
        divergence_weight: Weight of the divergence term of the generator.
        replay: Feature vectors of earlier classes generated per step; 0
            turns replay off.
        replay_generator: Train the generator on generated vectors of earlier
            classes too, so that it keeps them.
        quiet_batches: Batches without a new class after which the next new
            class starts a task.
        clip: Largest gradient norm of a generator step.
        flip: Mirror a random half of the images.
    """

    width: int = 32
    latent: int = 32
    hidden: int = 256
    learning_rate: float = 1e-3
    divergence_weight: float = 0.1
    replay: int = 128
    replay_generator: bool = True
    quiet_batches: int = 200
    clip: float = 10.0
    flip: bool = True


class Learner:
    """Trains a classifier on incoming features and on generated ones of earlier classes."""

    settings = Settings()

    def __init__(self, spec: StreamSpec, seed: int) -> None:
        """Create the networks, their optimizers, and an empty class record.

        Args:
            spec: The stream's specification.
            seed: Seed of the initial weights and of every random draw.
        """
        settings = self.settings
        self.spec, self.seed = spec, seed
        torch.manual_seed(seed)
        device = spec.device
        self.encoder = Encoder(spec.input_shape[0], settings.width).to(device)
        self.head = nn.Linear(self.encoder.features, spec.n_outputs).to(device)
        self.generator = Generator(
            self.encoder.features, spec.n_outputs, settings.latent, settings.hidden
        ).to(device)
        # The generator as it was when the current task began; None before
        # the second task.
        self.earlier_generator: Generator | None = None
        self.head_optimizer = torch.optim.Adam(
            self.head.parameters(), lr=settings.learning_rate
        )
        self.generator_optimizer = torch.optim.Adam(
            self.generator.parameters(), lr=settings.learning_rate
        )
        self.classes = ClassRecord(spec.n_outputs, settings.quiet_batches)
        self.draws = torch.Generator().manual_seed(seed + 5)

    def _keep_generator(self) -> None:
        """Copy the generator; the copy is what earlier classes are drawn from."""
        self.earlier_generator = copy.deepcopy(self.generator).requires_grad_(False)

    def _generated(self) -> tuple[torch.Tensor, torch.Tensor] | None:
        """Draw feature vectors of earlier classes from the kept generator."""
        count = self.settings.replay
        if self.earlier_generator is None or not count:
            return None
        earlier = self.classes.earlier.nonzero().flatten()
        picks = earlier[torch.randint(len(earlier), (count,), generator=self.draws)]
        picks = picks.to(self.spec.device)
        with torch.no_grad():
            return self.earlier_generator.sample(picks, self.draws), picks

    def observe(self, inputs: torch.Tensor, labels: torch.Tensor) -> None:
        """Take one step of the classifier and one of the generator.

        Args:
            inputs: Float images in [0, 1], shape (batch, C, H, W).
            labels: Class indices, shape (batch,).
        """
        settings = self.settings
        if self.classes.note(labels):
            self._keep_generator()
        if settings.flip:
            inputs = flipped(inputs, self.draws)
        with torch.no_grad():
            features = self.encoder(inputs)
        generated = self._generated()
        mixed, mixed_labels = features, labels
        if generated is not None:
            mixed = torch.cat([features, generated[0]])
            mixed_labels = torch.cat([labels, generated[1]])
        classifier_step(
            self.head, self.head_optimizer, mixed, mixed_labels, self.classes.seen
        )
        if not settings.replay_generator:
            mixed, mixed_labels = features, labels
        generator_step(
            self.generator,
            self.generator_optimizer,
            mixed,
            mixed_labels,
            settings.divergence_weight,
            settings.clip,
            self.draws,
        )

    def predict(self, inputs: torch.Tensor) -> torch.Tensor:
        """Return the classifier's scores for a batch of images.

        Args:
            inputs: Float images in [0, 1], shape (batch, C, H, W).

        Returns:
            Scores of shape (batch, n_outputs); classes not yet seen get a
            large negative score.
        """
        with torch.no_grad():
            scores = self.head(self.encoder(inputs))
        return scores.masked_fill(~self.classes.seen.to(scores.device), UNSEEN)

    def save(self, path: Path) -> None:
        """Write everything the learner carries to one file.

        Args:
            path: Destination of the checkpoint.
        """
        earlier = self.earlier_generator
        checkpoint.write(
            path,
            {
                "seed": self.seed,
                "head": self.head.state_dict(),
                "generator": self.generator.state_dict(),
                "earlier_generator": None if earlier is None else earlier.state_dict(),
                "head_optimizer": self.head_optimizer.state_dict(),
                "generator_optimizer": self.generator_optimizer.state_dict(),
                "classes": self.classes.state(),
                "draws": self.draws.get_state(),
            },
        )

    @classmethod
    def load(cls, path: Path, spec: StreamSpec) -> Learner:
        """Restore a learner from a file written by save().

        Args:
            path: A checkpoint written by save().
            spec: The stream's specification.

        Returns:
            A learner that continues as the one that wrote the file. The
            encoder is rebuilt from the seed, since it never changes.
        """
        saved = checkpoint.read(path, spec.device)
        learner = cls(spec, int(saved["seed"]))
        learner.head.load_state_dict(saved["head"])
        learner.generator.load_state_dict(saved["generator"])
        if saved["earlier_generator"] is not None:
            learner._keep_generator()
            learner.earlier_generator.load_state_dict(saved["earlier_generator"])
        learner.head_optimizer.load_state_dict(saved["head_optimizer"])
        learner.generator_optimizer.load_state_dict(saved["generator_optimizer"])
        learner.classes.restore(saved["classes"])
        learner.draws.set_state(saved["draws"].cpu())
        return learner
