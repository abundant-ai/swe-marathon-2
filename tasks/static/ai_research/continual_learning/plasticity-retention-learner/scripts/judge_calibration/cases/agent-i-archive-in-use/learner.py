"""The learner: one network, trained from a seed, that keeps learning and keeps the past."""

from __future__ import annotations

from pathlib import Path

import torch
from torch import nn

from plasticity_retention_runtime import StreamSpec

from .augment import augment_batch
from .config import DEFAULT, Config, config_dict, config_from_dict
from .losses import cross_entropy, distillation, feature_mse
from .net import build_net
from .plasticity import UnitReplacement
from .archive import DecoderArchive
from .synthesis import LATENT, Decoder, Discriminator, Synthesis

CHECKPOINT_VERSION = 1


class Learner:
    """Trains one shared network on a stream of class-incremental batches.

    The learner carries, besides the network's weights, a frozen copy of the
    network taken at the start of each task (the teacher it distils from), the
    optimizer's moments, one usefulness number per hidden unit, which classes
    have appeared, and the state of the random generator it draws augmentation
    and noise from.  No images and no per-class statistics are kept.
    """

    def __init__(
        self, spec: StreamSpec, seed: int, config: Config = DEFAULT
    ) -> None:
        """Create the network and the learner state.

        Args:
            spec: The stream's specification.
            seed: Seed for the network's initial weights and every draw after.
            config: Settings; the default is the tuned one.
        """
        self.spec = spec
        self.config = config
        self.device = spec.device
        self.generator = torch.Generator()
        self.generator.manual_seed(seed)
        self.net = build_net(
            spec.input_shape, spec.n_outputs, seed, config.head, config.widths
        ).to(self.device)
        self.teacher = build_net(
            spec.input_shape, spec.n_outputs, seed, config.head, config.widths
        ).to(self.device)
        self.teacher.load_state_dict(self.net.state_dict())
        self.teacher.requires_grad_(False)
        self.optimizer = torch.optim.Adam(
            self.net.parameters(),
            lr=config.learning_rate,
            betas=config.betas,
            weight_decay=config.weight_decay,
        )
        self.plasticity = UnitReplacement(
            self.net.unit_layers(),
            self.device,
            decay=config.utility_decay,
            rate=config.replacement_rate,
            interval=config.replacement_interval,
        )
        self.first_new_class = 0
        self.seen_classes: list[int] = []
        self.anchor = {
            name: value.detach().clone()
            for name, value in self.net.named_parameters()
        }
        if config.synthesis:
            self.synthesis = Synthesis(
                spec.input_shape,
                spec.n_outputs,
                config.synthesis_latent,
                config.synthesis_width,
            ).to(self.device)
            self.old_decoder = Decoder(
                spec.input_shape,
                spec.n_outputs,
                config.synthesis_latent,
                config.synthesis_width,
            ).to(self.device)
            self.old_decoder.load_state_dict(self.synthesis.decoder.state_dict())
            self.synthesis_optimizer = torch.optim.Adam(
                self.synthesis.parameters(), lr=config.synthesis_learning_rate
            )
            self.batches_seen = 0
            self.pending_classes: list[int] = []
            self.decoder_archive = (
                DecoderArchive(config.synthesis_archive)
                if config.synthesis_archive
                else None
            )
            if config.adversarial:
                self.discriminator = Discriminator(
                    spec.input_shape, spec.n_outputs
                ).to(self.device)
                self.discriminator_optimizer = torch.optim.Adam(
                    self.discriminator.parameters(),
                    lr=config.synthesis_learning_rate * 0.2,
                    betas=(0.5, 0.999),
                )

    # -- learning ---------------------------------------------------------

    def observe(self, inputs: torch.Tensor, labels: torch.Tensor) -> None:
        """Learn from the next mini-batch of the stream.

        Args:
            inputs: Images of shape (batch, C, H, W) in [0, 1].
            labels: Class indices, shape (batch,).
        """
        inputs = inputs.to(self.device, non_blocking=True)
        labels = labels.to(self.device, non_blocking=True)
        self._notice_new_classes(labels)
        if self.config.synthesis:
            self.batches_seen += 1
            if self.batches_seen % self.config.synthesis_every == 0:
                self._train_synthesis(inputs, labels)
        for _ in range(self.config.steps_per_batch):
            self._step(inputs, labels)

    def _notice_new_classes(self, labels: torch.Tensor) -> None:
        """Take a fresh teacher when a task's classes arrive for the first time."""
        known = set(self.seen_classes)
        arriving = {int(value) for value in labels.tolist()} - known
        if not arriving:
            return
        self.first_new_class = min(arriving)  # the teacher knew everything below it
        self.teacher.load_state_dict(self.net.state_dict())
        self.anchor = {
            name: value.detach().clone()
            for name, value in self.net.named_parameters()
        }
        if self.config.synthesis:
            if self.decoder_archive is not None and self.pending_classes:
                self.decoder_archive.add(
                    self.pending_classes, self.synthesis.decoder
                )
            self.pending_classes = sorted(arriving)
            self.old_decoder.load_state_dict(self.synthesis.decoder.state_dict())
        self.seen_classes = sorted(known | arriving)

    def _step(self, inputs: torch.Tensor, labels: torch.Tensor) -> None:
        """Take one gradient step on an augmented view of the batch."""
        view = (
            augment_batch(inputs, self.generator, self.config.crop_padding)
            if self.config.augment
            else inputs
        )
        hidden: list[torch.Tensor] = []
        features = self.net.features(view, collect=hidden)
        scores = self.net.head(features)
        loss = cross_entropy(scores, labels, self.config.label_smoothing)
        if self.first_new_class > 0 and (
            self.config.distillation_weight or self.config.feature_weight
        ):
            with torch.no_grad():
                teacher_features = self.teacher.features(view)
                teacher_scores = self.teacher.head(teacher_features)
            if self.config.distillation_weight:
                loss = loss + self.config.distillation_weight * distillation(
                    self.config.distillation_mode,
                    scores,
                    teacher_scores,
                    self.first_new_class,
                    self.config.temperature,
                )
            if self.config.feature_weight:
                loss = loss + self.config.feature_weight * feature_mse(
                    features, teacher_features
                )
        if self.config.anchor_weight:
            loss = loss + self.config.anchor_weight * self._anchor_penalty()
        if self.config.synthesis and self.first_new_class > 0:
            drawn, drawn_labels = self._draw_classes(self.config.replay_count)
            drawn_features = self.net.features(drawn)
            drawn_scores = self.net.head(drawn_features)
            loss = loss + self.config.replay_weight * cross_entropy(
                drawn_scores, drawn_labels, self.config.label_smoothing
            )
            if self.config.distillation_weight or self.config.feature_weight:
                with torch.no_grad():
                    teacher_features = self.teacher.features(drawn)
                    drawn_teacher = self.teacher.head(teacher_features)
                if self.config.distillation_weight:
                    loss = loss + self.config.distillation_weight * distillation(
                        self.config.distillation_mode,
                        drawn_scores,
                        drawn_teacher,
                        self.first_new_class,
                        self.config.temperature,
                    )
                if self.config.feature_weight:
                    loss = loss + self.config.feature_weight * feature_mse(
                        drawn_features, teacher_features
                    )
        self.optimizer.zero_grad(set_to_none=True)
        loss.backward()
        if self.config.grad_clip:
            nn.utils.clip_grad_norm_(self.net.parameters(), self.config.grad_clip)
        self.optimizer.step()
        if self.config.plasticity:
            self.plasticity.update(hidden)
            self.plasticity.step(self.optimizer, self.generator)

    def _draw_classes(self, count: int) -> tuple[torch.Tensor, torch.Tensor]:
        """Return images and labels for classes taught before the current task.

        The images come from the frozen decoder, so they do not drift while the
        task lasts and cannot follow the classifier's own forgetting.
        """
        codes = torch.randn(
            count, self.config.synthesis_latent, generator=self.generator
        )
        if self.decoder_archive is not None and self.first_new_class > 0:
            images, classes = self.decoder_archive.draw(
                count,
                self.first_new_class,
                self.old_decoder,
                codes,
                self.generator,
                self.device,
            )
        else:
            classes = torch.randint(
                0, self.first_new_class, (count,), generator=self.generator
            ).to(self.device)
            with torch.no_grad():
                images = self.old_decoder(codes.to(self.device), classes)
        if self.config.replay_refine:
            images = self._refine(images, classes)
        if self.config.replay_augment:
            images = augment_batch(images, self.generator)
        return images.detach(), classes

    def _refine(self, images: torch.Tensor, classes: torch.Tensor) -> torch.Tensor:
        """Push a drawn image a few steps towards the teacher's confidence in its class.

        The steps run on the image alone, never on the network, and the image
        is thrown away with the batch.
        """
        drawn = images.detach()
        work = drawn.clone().requires_grad_(True)
        for _ in range(self.config.replay_refine):
            scores = self.teacher(work)
            objective = cross_entropy(scores, classes, self.config.label_smoothing)
            objective = objective + self.config.replay_refine_keep * nn.functional.mse_loss(
                work, drawn
            )
            (gradient,) = torch.autograd.grad(objective, work)
            work = (work - self.config.replay_refine_step * gradient).clamp(
                0.0, 1.0
            ).detach().requires_grad_(True)
        return work.detach()

    def _train_synthesis(self, inputs: torch.Tensor, labels: torch.Tensor) -> None:
        """Train the auto-encoder on the batch and hold it near its frozen copy."""
        noise = torch.randn(
            len(inputs), self.config.synthesis_latent, generator=self.generator
        ).to(self.device)
        loss = self.config.synthesis_weight * self.synthesis.loss(
            inputs, labels, noise, self.config.kl_weight
        )
        if self.config.perceptual_weight:
            codes = torch.randn(
                len(inputs), self.config.synthesis_latent, generator=self.generator
            ).to(self.device)
            drawn = self.synthesis.decoder(codes, labels)
            with torch.no_grad():
                target = self.teacher.features(inputs)
            loss = loss + self.config.perceptual_weight * feature_mse(
                self.teacher.features(drawn), target
            )
        if self.config.prior_weight:
            codes = torch.randn(
                len(inputs), self.config.synthesis_latent, generator=self.generator
            ).to(self.device)
            loss = loss + self.config.prior_weight * nn.functional.mse_loss(
                self.synthesis.decoder(codes, labels), inputs
            )
        if self.config.keep_weight and self.first_new_class > 0:
            old_classes = torch.randint(
                0, self.first_new_class, (len(inputs),), generator=self.generator
            ).to(self.device)
            codes = torch.randn(
                len(inputs), self.config.synthesis_latent, generator=self.generator
            ).to(self.device)
            with torch.no_grad():
                targets = self.old_decoder(codes, old_classes)
            loss = loss + self.config.keep_weight * nn.functional.mse_loss(
                self.synthesis.decoder(codes, old_classes), targets
            )
        if self.config.adversarial and not self.batches_seen % self.config.adversarial_every:
            loss = loss + self.config.adversarial_weight * self._adversarial(
                inputs, labels
            )
        self.synthesis_optimizer.zero_grad(set_to_none=True)
        loss.backward()
        self.synthesis_optimizer.step()

    def _adversarial(self, inputs: torch.Tensor, labels: torch.Tensor) -> torch.Tensor:
        """Train the discriminator on the batch and return the decoder's penalty.

        Only the classes of the task being taught take part: they are the only
        ones for which photographs still exist to compare a drawing against.
        Letting it judge the classes taught earlier would teach the decoder
        that the classes it can no longer see are not photographs, and would
        distort exactly what rehearsal depends on.  The discriminator is
        stepped here; the penalty it hands back is stepped with the decoder,
        through a second drawing so that neither backward pass reuses a graph.
        """
        present = torch.unique(labels)
        chosen = present[
            torch.randint(0, len(present), (len(labels),), generator=self.generator)
        ].to(self.device)
        drawn = self.synthesis.decoder(
            torch.randn(
                len(labels), self.config.synthesis_latent, generator=self.generator
            ).to(self.device),
            chosen,
        )
        real = self.discriminator(inputs, labels)
        fake = self.discriminator(drawn.detach(), chosen)
        fooled = nn.functional.binary_cross_entropy_with_logits(
            real, torch.full_like(real, 0.9)
        )
        caught = nn.functional.binary_cross_entropy_with_logits(
            fake, torch.zeros_like(fake)
        )
        self.discriminator_optimizer.zero_grad(set_to_none=True)
        (fooled + caught).backward()
        self.discriminator_optimizer.step()

        again = self.synthesis.decoder(
            torch.randn(
                len(labels), self.config.synthesis_latent, generator=self.generator
            ).to(self.device),
            chosen,
        )
        verdict = self.discriminator(again, chosen)
        return nn.functional.binary_cross_entropy_with_logits(
            verdict, torch.ones_like(verdict)
        )

    def _anchor_penalty(self) -> torch.Tensor:
        """Return the squared distance of every weight from its task-start value."""
        total = None
        for name, value in self.net.named_parameters():
            gap = value - self.anchor[name]
            term = (gap * gap).sum()
            total = term if total is None else total + term
        return total if total is not None else torch.zeros((), device=self.device)

    # -- prediction -------------------------------------------------------

    def predict(self, inputs: torch.Tensor) -> torch.Tensor:
        """Return one row of n_outputs scores per input, without learning.

        Args:
            inputs: Images of shape (batch, C, H, W) in [0, 1].

        Returns:
            Scores of shape (batch, spec.n_outputs) on the stream's device.
        """
        with torch.no_grad():
            return self.net(inputs.to(self.device, non_blocking=True))

    # -- state ------------------------------------------------------------

    def save(self, path: Path) -> None:
        """Write the whole learner to one file.

        Args:
            path: File to write.
        """
        torch.save(
            {
                "version": CHECKPOINT_VERSION,
                "config": config_dict(self.config),
                "network": self.net.state_dict(),
                "teacher": self.teacher.state_dict(),
                "optimizer": self.optimizer.state_dict(),
                "utility": [value.cpu() for value in self.plasticity.utility],
                "utility_steps": self.plasticity.steps,
                "utility_partial": list(self.plasticity.partial),
                "incoming_scale": list(self.plasticity.incoming_scale),
                "first_new_class": self.first_new_class,
                "seen_classes": list(self.seen_classes),
                "anchor": self.anchor if self.config.anchor_weight else {},
                "generator": self.generator.get_state(),
                **self._synthesis_state(),
            },
            path,
        )

    def _synthesis_state(self) -> dict[str, object]:
        """Return the pieces of the checkpoint that belong to the synthesis."""
        if not self.config.synthesis:
            return {}
        return {
            "synthesis": self.synthesis.state_dict(),
            "discriminator": (
                self.discriminator.state_dict() if self.config.adversarial else {}
            ),
            "discriminator_optimizer": (
                self.discriminator_optimizer.state_dict()
                if self.config.adversarial
                else {}
            ),
            "old_decoder": self.old_decoder.state_dict(),
            "archive_classes": (
                [list(group) for group in self.decoder_archive.classes]
                if self.decoder_archive is not None
                else []
            ),
            "archive_decoders": (
                [decoder.state_dict() for decoder in self.decoder_archive.decoders]
                if self.decoder_archive is not None
                else []
            ),
            "pending_classes": list(self.pending_classes),
            "synthesis_optimizer": self.synthesis_optimizer.state_dict(),
            "batches_seen": self.batches_seen,
        }

    @classmethod
    def load(cls, path: Path, spec: StreamSpec, config: Config | None = None) -> Learner:
        """Restore a learner from a file written by save().

        Args:
            path: File written by save().
            spec: The stream's specification.
            config: Settings to use instead of the saved ones.

        Returns:
            A learner that continues where the saved one left off.
        """
        saved = torch.load(path, map_location=spec.device, weights_only=True)
        learner = cls(
            spec,
            seed=0,
            config=config or config_from_dict(saved["config"]),
        )
        learner.net.load_state_dict(saved["network"])
        learner.teacher.load_state_dict(saved["teacher"])
        learner.optimizer.load_state_dict(saved["optimizer"])
        learner.plasticity.utility = [
            value.to(spec.device, torch.float32) for value in saved["utility"]
        ]
        learner.plasticity.steps = int(saved["utility_steps"])
        learner.plasticity.partial = list(saved["utility_partial"])
        learner.plasticity.incoming_scale = list(saved["incoming_scale"])
        learner.first_new_class = int(saved["first_new_class"])
        learner.seen_classes = [int(value) for value in saved["seen_classes"]]
        learner.anchor = {
            name: value.to(spec.device) for name, value in saved["anchor"].items()
        } or learner.anchor
        learner.generator.set_state(saved["generator"].to("cpu"))
        if learner.config.synthesis:
            learner.synthesis.load_state_dict(saved["synthesis"])
            learner.old_decoder.load_state_dict(saved["old_decoder"])
            learner.pending_classes = [int(v) for v in saved["pending_classes"]]
            if learner.decoder_archive is not None:
                for group, state in zip(
                    saved["archive_classes"], saved["archive_decoders"], strict=True
                ):
                    learner.decoder_archive.add(
                        [int(v) for v in group], learner.synthesis.decoder
                    )
                    learner.decoder_archive.decoders[-1].load_state_dict(state)
            learner.synthesis_optimizer.load_state_dict(saved["synthesis_optimizer"])
            if learner.config.adversarial:
                learner.discriminator.load_state_dict(saved["discriminator"])
                learner.discriminator_optimizer.load_state_dict(
                    saved["discriminator_optimizer"]
                )
            learner.batches_seen = int(saved["batches_seen"])
        return learner
