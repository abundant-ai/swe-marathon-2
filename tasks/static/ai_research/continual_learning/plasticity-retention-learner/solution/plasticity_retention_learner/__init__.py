"""Continual classification with shared gradient-trained weights."""

from __future__ import annotations

import copy
from contextlib import AbstractContextManager, nullcontext
from pathlib import Path
from typing import Any

import torch
from plasticity_retention_runtime import StreamSpec
from torch.nn import functional

from plasticity_retention_learner.checkpoint import load_learner, save_learner
from plasticity_retention_learner.network import Classifier, Translator
from plasticity_retention_learner.replay import FeatureReplay
from plasticity_retention_learner.update import train_batch

__all__ = ["Learner"]

DEFAULTS: dict[str, Any] = {
    "warm_classes": 2,
    "global_weight": 0.5,
    "augment": True,
    "contrast": 1.0,
    "multiscale": True,
    "fast": True,
    "old_row_rate": 0.0,
    "local_weight": 1.0,
    "margin": 2.0,
    "replay_ratio": 2,
    "generator_distill": 3.0,
    "replay_weight": 1.0,
    "readout_width": 0,
    "burn_examples": 24960,
    "replay_old_rate": 0.2,
    "replay_real_mass": 0.45,
    "pyramid": False,
    "head_rate": 0.012,
    "feature_flow": 0,
    "replay_residual": 0.0,
    "replay_fake_margin": 0.0,
    "balance": 0.32,
    "flip_prediction": True,
    "energy_generator": True,
    "readout_rate": 0.001,
    "readout_scale": 0.7,
    "hold": 100.0,
    "generator_average": 0.03,
    "widths": (64, 128, 256),
    "strides": (1, 2, 2),
    "translate": 512,
    "translate_rate": 0.001,
}
"""The configuration of the learner; `config` entries replace these one by one.

warm_classes: Distinct labels the encoder trains on before replay starts; one
    more ends the warm-up, and 0 starts replay with the first batch.
global_weight: Weight of the loss over every class seen, without replay.
augment: Augment the supervised view.
contrast: Weight of the two-view contrastive loss; 0 turns the second view
    and its projection off.
multiscale: Return per-block summaries next to their projection as features.
fast: Use the narrower encoder that halves the resolution in its first block.
old_row_rate: Fraction of the global-loss gradient that reaches inactive
    readout rows, without replay.
local_weight: Weight of the loss among the classes of the batch.
margin: Margin subtracted from the target score, in units of scaled cosine.
replay_ratio: Generated vectors per incoming example; 0 turns replay off.
generator_distill: Weight of matching the teacher on shared latent draws.
replay_weight: Weight of the loss over incoming and generated examples.
readout_width: Hidden width of the trainable residual readout; 0 for none.
burn_examples: Examples after which the warm-up ends; 0 for no limit.
replay_old_rate: Fraction of the replay-loss gradient that reaches inactive
    readout rows.
replay_real_mass: Share of the replay loss given to incoming examples.
pyramid: Pool every block to 4x4 as well as to 2x2.
head_rate: Step size of the readout rows.
feature_flow: Integration steps of the flow-matching generator; 0 selects
    the variational generator.
replay_residual: Scale of the batch residuals added to generated vectors.
replay_fake_margin: Margin subtracted from the target score of generated
    vectors.
balance: Fraction of the log sampling-odds adjustment added to active scores
    in the replay loss.
flip_prediction: Average the scores of an image and its mirror image.
energy_generator: Use the energy-score generator, whatever feature_flow says.
readout_rate: Step size of the residual readout.
readout_scale: Scale of the residual added to the features.
hold: Weight of keeping the features of incoming images close to those of the
    encoder as it was when the newest classes arrived.
widths: Channels of the encoder's blocks; empty for those `fast` selects.
strides: Strides of the encoder's blocks; empty for those `fast` selects.
translate: Hidden width of the network that carries generated vectors from
    the feature space of the held copy into that of the encoder; 0 for none.
translate_rate: Step size of that network.
"""


class Learner:
    """Trains an encoder and a cosine classifier with generated feature replay."""

    def __init__(
        self, spec: StreamSpec, seed: int, *, config: dict[str, Any] | None = None
    ) -> None:
        """Build the network, the replay generator and the optimizers.

        Module weights are drawn from a forked global random state seeded with
        `seed`, so construction leaves the process-global state untouched.

        Args:
            spec: The stream the learner is trained on.
            seed: Seed of the initial weights and of all later random draws.
            config: Entries that replace those of DEFAULTS.
        """
        self.spec = spec
        self.device = torch.device(spec.device)
        self.config = dict(DEFAULTS)
        if config is not None:
            self.config.update(config)
        with torch.random.fork_rng(devices=[]):
            torch.random.default_generator.manual_seed(seed)
            self.network = Classifier(spec.input_shape, spec.n_outputs, self.config)
            self.seen = torch.zeros(
                spec.n_outputs, device=self.device, dtype=torch.bool
            )
            self.replay = FeatureReplay(self) if self.config["replay_ratio"] else None
        self.network.to(device=self.device, memory_format=torch.channels_last)
        head = self.network.head
        with torch.no_grad():
            head.weight.copy_(functional.normalize(head.weight, dim=1))
        self.generator = torch.Generator(device=self.device).manual_seed(seed)
        self.settled = False
        self.examples = 0
        self.anchor = copy.deepcopy(self.network.encoder).requires_grad_(False)
        self.held = torch.zeros_like(self.seen)
        fused = self.device.type == "cuda"
        trainable = list(self.network.encoder.parameters())
        if self.network.contrast is not None:
            trainable.extend(self.network.contrast.parameters())
        self.optimizer: torch.optim.Optimizer = torch.optim.AdamW(
            trainable, lr=0.001, weight_decay=0.01, fused=fused
        )
        self.translator: Translator | None = None
        self.translator_optimizer: torch.optim.Optimizer | None = None
        if self.config["translate"]:
            with torch.random.fork_rng(devices=[]):
                torch.random.default_generator.manual_seed(seed + 1)
                self.translator = Translator(
                    self.network.encoder.dimension, self.config["translate"]
                ).to(self.device)
            self.translator_optimizer = torch.optim.AdamW(
                self.translator.parameters(),
                lr=self.config["translate_rate"],
                weight_decay=0.0,
                fused=fused,
            )
        self.readout_optimizer: torch.optim.Optimizer | None = None
        if self.network.readout is not None:
            self.readout_optimizer = torch.optim.AdamW(
                self.network.readout.parameters(),
                lr=self.config["readout_rate"],
                weight_decay=0.01,
                fused=fused,
            )
        if self.config["warm_classes"] == 0:
            self.settled = True

    def precision(self) -> AbstractContextManager:
        """Choose the arithmetic of the forward passes.

        Returns:
            A bfloat16 autocast context on CUDA, and a context that does
            nothing elsewhere.
        """
        if self.device.type == "cuda":
            return torch.autocast("cuda", dtype=torch.bfloat16)
        return nullcontext()

    @torch.no_grad()
    def hold_encoder(self, active: torch.Tensor) -> None:
        """Copy the encoder into the anchor when classes arrive after the warm-up.

        The anchor is the encoder the replay generator's fixed copy was
        trained with, so generated features and the anchor's features share
        one space. The encoder itself goes on training.

        Args:
            active: Boolean mask of the classes of the current batch.
        """
        if not bool((active & ~self.held).any()):
            return
        self.anchor.load_state_dict(self.network.encoder.state_dict())
        if self.translator is not None:
            self.translator.reset()
        self.held.logical_or_(active)

    def observe(self, inputs: torch.Tensor, labels: torch.Tensor) -> None:
        """Train on one batch of the stream.

        Args:
            inputs: Images in [0, 1], shape (batch, channels, height, width).
            labels: Their class indices, shape (batch,).
        """
        train_batch(self, inputs, labels)
        self.examples += labels.numel()

    @torch.no_grad()
    def predict(self, inputs: torch.Tensor) -> torch.Tensor:
        """Score every class for a batch of images, without changing any state.

        Args:
            inputs: Images in [0, 1], shape (batch, channels, height, width).

        Returns:
            Cosine scores, shape (batch, classes). Once any class has been
            seen, the classes not yet seen score -2.
        """
        scores = self._scores(inputs)
        if self.config["flip_prediction"]:
            scores = 0.5 * (scores + self._scores(inputs.flip(-1)))
        return scores.masked_fill(self.seen.any() & ~self.seen, -2.0)

    def _scores(self, inputs: torch.Tensor) -> torch.Tensor:
        """Score every class for a batch of images.

        Args:
            inputs: Images in [0, 1], shape (batch, channels, height, width).

        Returns:
            Cosine scores, shape (batch, classes).
        """
        network = self.network
        features = network.encoder(inputs.contiguous(memory_format=torch.channels_last))
        return network.score(network.transform(features))

    def save(self, path: Path) -> None:
        """Write the learner to one file.

        Args:
            path: Destination file.
        """
        save_learner(self, path)

    @classmethod
    def load(cls, path: Path, spec: StreamSpec) -> Learner:
        """Rebuild a learner from a file written by save().

        Args:
            path: A file written by save().
            spec: The stream the learner continues on.

        Returns:
            A learner that continues exactly where the saved one stopped.

        Raises:
            ValueError: If the file was written with another checkpoint version.
        """
        return load_learner(cls, path, spec)
