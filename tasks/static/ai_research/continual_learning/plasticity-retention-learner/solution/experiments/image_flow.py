"""Train a fully plastic CNN with samples from a shared conditional image flow."""

from __future__ import annotations

import copy
import math
from contextlib import AbstractContextManager, nullcontext
from pathlib import Path
from typing import Any

import torch
from plasticity_retention_learner.network import Classifier
from plasticity_retention_learner.update import augment
from plasticity_retention_runtime import StreamSpec
from torch import nn
from torch.nn import functional

MASKED = -10000.0


class FlowBlock(nn.Module):
    """Two convolutions whose output is scaled and shifted by a condition."""

    def __init__(self, incoming: int, outgoing: int, condition_size: int) -> None:
        """Build the convolutions, the normalizations and the condition layer.

        Args:
            incoming: Channels of the input.
            outgoing: Channels of the output.
            condition_size: Length of the condition vector.
        """
        super().__init__()
        self.conv1 = nn.Conv2d(incoming, outgoing, 3, padding=1)
        self.conv2 = nn.Conv2d(outgoing, outgoing, 3, padding=1)
        self.norm1 = nn.GroupNorm(8, outgoing)
        self.norm2 = nn.GroupNorm(8, outgoing)
        self.condition = nn.Linear(condition_size, 2 * outgoing)
        self.skip = nn.Identity()
        if incoming != outgoing:
            self.skip = nn.Conv2d(incoming, outgoing, 1)

    def forward(self, image: torch.Tensor, condition: torch.Tensor) -> torch.Tensor:
        """Apply the block.

        Args:
            image: Activations, shape (batch, incoming, height, width).
            condition: Condition vectors, shape (batch, condition_size).

        Returns:
            Activations with `outgoing` channels at the same resolution.
        """
        scale, offset = self.condition(condition).chunk(2, dim=1)
        hidden = functional.silu(self.norm1(self.conv1(image)))
        hidden = self.norm2(self.conv2(hidden))
        hidden = hidden * (1 + scale[:, :, None, None]) + offset[:, :, None, None]
        return self.skip(image) + 0.5 * functional.silu(hidden)


class ImageFlow(nn.Module):
    """A small U-shaped velocity network conditioned on time and class."""

    def __init__(self, channels: int, outputs: int, width: int) -> None:
        """Build the embedding, the time network and the blocks.

        Args:
            channels: Channels of the images.
            outputs: Number of classes.
            width: Channels of the first block.
        """
        super().__init__()
        self.embedding = nn.Embedding(outputs, 96)
        self.time = nn.Sequential(nn.Linear(16, 96), nn.SiLU(), nn.Linear(96, 96))
        self.stem = nn.Conv2d(channels, width, 3, padding=1)
        self.enc1 = FlowBlock(width, width, 96)
        self.enc2 = FlowBlock(width, width * 2, 96)
        self.mid = FlowBlock(width * 2, width * 2, 96)
        self.dec2 = FlowBlock(width * 4, width * 2, 96)
        self.dec1 = FlowBlock(width * 3, width, 96)
        self.out = nn.Conv2d(width, channels, 3, padding=1)
        self.register_buffer("frequencies", torch.arange(1, 9).float() * math.pi)

    def forward(
        self, state: torch.Tensor, time: torch.Tensor, classes: torch.Tensor
    ) -> torch.Tensor:
        """Predict the velocity of a state on the path from noise to images.

        Args:
            state: Points on the path, shape (batch, channels, height, width).
            time: Their times in [0, 1], shape (batch,).
            classes: Class indices, shape (batch,).

        Returns:
            Velocities of the same shape as the state.
        """
        phase = time[:, None] * self.frequencies
        condition = self.time(torch.cat((phase.sin(), phase.cos()), dim=1))
        condition = condition + self.embedding(classes)
        layer1 = self.enc1(self.stem(state), condition)
        layer2 = self.enc2(functional.avg_pool2d(layer1, 2), condition)
        middle = self.mid(functional.avg_pool2d(layer2, 2), condition)
        raised = functional.interpolate(middle, scale_factor=2)
        up2 = self.dec2(torch.cat((raised, layer2), dim=1), condition)
        raised = functional.interpolate(up2, scale_factor=2)
        up1 = self.dec1(torch.cat((raised, layer1), dim=1), condition)
        return self.out(up1).float()

    @torch.no_grad()
    def sample(
        self, state: torch.Tensor, classes: torch.Tensor, steps: int
    ) -> torch.Tensor:
        """Integrate noise to images with Euler steps.

        Args:
            state: Standard normal draws, shape (batch, channels, height, width).
            classes: Class indices, shape (batch,).
            steps: Number of integration steps.

        Returns:
            Images in [-1, 1].
        """
        for step in range(steps):
            time = state.new_full((state.shape[0],), step / steps)
            state = state + self(state, time, classes) / steps
        return state.clamp(-1, 1)


class Learner:
    """Trains every weight on incoming images and on images sampled from a flow."""

    def __init__(
        self, spec: StreamSpec, seed: int, *, config: dict[str, Any] | None = None
    ) -> None:
        """Build the flow, its two copies, the classifier and the optimizers.

        Args:
            spec: The stream the learner is trained on.
            seed: Seed of the initial weights and of all later random draws.
            config: Entries that replace the default settings.
        """
        self.spec = spec
        self.device = torch.device(spec.device)
        self.config = {
            "flow_width": 40,
            "steps": 4,
            "interval": 2,
            "old_mass": 0.5,
            "replay_ratio": 1,
            "distill": 1.5,
            "size": 16,
            "teacher_momentum": 0.99,
            "local_weight": 0.4,
            "mask_no_replay": True,
            "flow_rehearsal": 0.1,
        }
        if config:
            self.config.update(config)
        network_config = {
            "fast": True,
            "multiscale": True,
            "contrast": 0,
            "readout_width": 0,
        }
        with torch.random.fork_rng(devices=[]):
            torch.random.default_generator.manual_seed(seed)
            self.flow = ImageFlow(
                spec.input_shape[0], spec.n_outputs, self.config["flow_width"]
            )
            self.network = Classifier(spec.input_shape, spec.n_outputs, network_config)
        self.flow.to(device=self.device, memory_format=torch.channels_last)
        self.network.to(device=self.device, memory_format=torch.channels_last)
        self.average = copy.deepcopy(self.flow).requires_grad_(False)
        self.teacher = copy.deepcopy(self.flow).requires_grad_(False)
        self.generator = torch.Generator(device=self.device).manual_seed(seed)
        self.seen = torch.zeros(spec.n_outputs, dtype=torch.bool, device=self.device)
        self.old = torch.zeros_like(self.seen)
        self.has_old = False
        self.step = 0
        fused = self.device.type == "cuda"
        self.flow_optimizer = torch.optim.AdamW(
            self.flow.parameters(), lr=0.001, fused=fused
        )
        self.optimizer = torch.optim.AdamW(
            self.network.parameters(), lr=0.001, fused=fused
        )

    def precision(self) -> AbstractContextManager:
        """Choose the arithmetic of the forward passes.

        Returns:
            A bfloat16 autocast context on CUDA, and a context that does
            nothing elsewhere.
        """
        if self.device.type == "cuda":
            return torch.autocast("cuda", dtype=torch.bfloat16)
        return nullcontext()

    def noise(self, shape: tuple[int, ...]) -> torch.Tensor:
        """Draw standard normal images.

        Args:
            shape: Shape of the batch, (batch, channels, height, width).

        Returns:
            The draws, in channels-last memory order.
        """
        draws = torch.randn(shape, generator=self.generator, device=self.device)
        return draws.contiguous(memory_format=torch.channels_last)

    def time(self, count: int) -> torch.Tensor:
        """Draw uniform times.

        Args:
            count: Number of times.

        Returns:
            Times in [0, 1), shape (count,).
        """
        return torch.rand(count, generator=self.generator, device=self.device)

    def make_state(
        self, images: torch.Tensor
    ) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
        """Draw a training point of flow matching for every image.

        Args:
            images: Images in [-1, 1].

        Returns:
            The points on the paths, their times, and the target velocities.
        """
        time = self.time(images.shape[0])
        noise = self.noise(images.shape)
        state = torch.lerp(noise, images, time[:, None, None, None])
        return state, time, images - noise

    def shrink(self, inputs: torch.Tensor) -> torch.Tensor:
        """Average images down to the working resolution.

        Args:
            inputs: Images, shape (batch, channels, height, width).

        Returns:
            Images of the configured size, in channels-last memory order.
        """
        size = self.config["size"]
        pooled = functional.adaptive_avg_pool2d(inputs, (size, size))
        return pooled.contiguous(memory_format=torch.channels_last)

    def classifier_loss(
        self,
        logits: torch.Tensor,
        labels: torch.Tensor,
        replay_labels: torch.Tensor | None,
        active: torch.Tensor,
        replayed: bool,
    ) -> torch.Tensor:
        """Compute the classification loss of incoming and sampled images.

        Args:
            logits: Training scores, incoming images first, shape (rows, classes).
            labels: Class indices of the incoming images.
            replay_labels: Class indices of the sampled images, if there are any.
            active: Boolean mask of the classes of the current batch.
            replayed: Whether the logits include sampled images.

        Returns:
            The loss.
        """
        cfg = self.config
        real_logits = logits[: labels.numel()]
        if not replayed:
            mask = active if cfg["mask_no_replay"] else self.seen
            return functional.cross_entropy(
                real_logits.masked_fill(~mask, MASKED), labels
            )
        local_loss = functional.cross_entropy(
            real_logits.masked_fill(~active, MASKED), labels
        )
        fake_logits = logits[labels.numel() :]
        real_loss = functional.cross_entropy(
            real_logits.masked_fill(~self.seen, MASKED), labels
        )
        fake_loss = functional.cross_entropy(
            fake_logits.masked_fill(~self.seen, MASKED), replay_labels
        )
        old_mass = cfg["old_mass"]
        return (
            cfg["local_weight"] * local_loss
            + (1 - old_mass) * real_loss
            + old_mass * fake_loss
        )

    def observe(self, inputs: torch.Tensor, labels: torch.Tensor) -> None:
        """Train the flow and the classifier on one batch of the stream.

        Args:
            inputs: Images in [0, 1], shape (batch, channels, height, width).
            labels: Their class indices, shape (batch,).
        """
        cfg = self.config
        active = torch.zeros_like(self.seen).scatter_(0, labels, True)
        if bool((active & ~self.seen).any()):
            self.teacher.load_state_dict(self.average.state_dict())
            self.old.copy_(self.seen)
            self.has_old = bool(self.old.any())
            self.seen.logical_or_(active)

        inputs = augment(self.shrink(inputs), self.generator)
        images = inputs * 2 - 1
        state, time, velocity = self.make_state(images)
        generated, replay_labels = None, None
        with self.precision():
            flow_loss = functional.mse_loss(self.flow(state, time, labels), velocity)
            if self.has_old:
                made_samples = (
                    self.step % cfg["interval"] == 0 and cfg["replay_ratio"] > 0
                )
                replay_count = labels.numel()
                if made_samples:
                    replay_count = labels.numel() * cfg["replay_ratio"]
                replay_labels = torch.multinomial(
                    self.old.float(), replay_count, True, generator=self.generator
                )
                if made_samples:
                    generated = self.teacher.sample(
                        self.noise((replay_count, *images.shape[1:])),
                        replay_labels,
                        cfg["steps"],
                    )
                    old_state, old_time, recorded = self.make_state(generated)
                else:
                    old_state, old_time = state, time
                with torch.no_grad():
                    teacher_velocity = self.teacher(old_state, old_time, replay_labels)
                old_velocity = self.flow(old_state, old_time, replay_labels)
                distill_loss = functional.mse_loss(old_velocity, teacher_velocity)
                flow_loss = flow_loss + cfg["distill"] * distill_loss
                if made_samples and cfg["flow_rehearsal"]:
                    rehearsal_loss = functional.mse_loss(old_velocity, recorded)
                    flow_loss = flow_loss + cfg["flow_rehearsal"] * rehearsal_loss

            batch = inputs
            if generated is not None:
                batch = torch.cat((inputs, generated.add(1).mul(0.5)))
            features = self.network.encoder(
                batch.contiguous(memory_format=torch.channels_last)
            )
        logits = self.network.score(features, training=True)
        classifier_loss = self.classifier_loss(
            logits, labels, replay_labels, active, generated is not None
        )
        flow_loss.backward()
        classifier_loss.backward()
        self.flow_optimizer.step()
        self.optimizer.step()
        self.flow_optimizer.zero_grad(set_to_none=True)
        self.optimizer.zero_grad(set_to_none=True)
        with torch.no_grad():
            torch._foreach_lerp_(
                list(self.average.parameters()),
                list(self.flow.parameters()),
                1.0 - cfg["teacher_momentum"],
            )
        self.step += 1

    @torch.no_grad()
    def predict(self, inputs: torch.Tensor) -> torch.Tensor:
        """Score every class for a batch of images, without changing any state.

        Args:
            inputs: Images in [0, 1], shape (batch, channels, height, width).

        Returns:
            Cosine scores, shape (batch, classes). Once any class has been
            seen, the classes not yet seen score -2.
        """
        scores = self.network.score(self.network.encoder(self.shrink(inputs)))
        return scores.masked_fill(self.seen.any() & ~self.seen, -2.0)

    def save(self, path: Path) -> None:
        """Write the learner to one file.

        Args:
            path: Destination file.
        """
        network_names = ("network", "flow", "teacher", "average")
        optimizer_names = ("optimizer", "flow_optimizer")
        state = {
            "networks": {
                name: getattr(self, name).state_dict() for name in network_names
            },
            "optimizers": {
                name: getattr(self, name).state_dict() for name in optimizer_names
            },
            "config": self.config,
            "seen": self.seen,
            "old": self.old,
            "has_old": self.has_old,
            "step": self.step,
            "generator": self.generator.get_state(),
        }
        torch.save(state, path)

    @classmethod
    def load(cls, path: Path, spec: StreamSpec) -> Learner:
        """Rebuild a learner from a file written by save().

        Args:
            path: A file written by save().
            spec: The stream the learner continues on.

        Returns:
            A learner that continues exactly where the saved one stopped.
        """
        state = torch.load(path, map_location="cpu", weights_only=True)
        learner = cls(spec, 0, config=state["config"])
        for key in ("networks", "optimizers"):
            for name, values in state[key].items():
                getattr(learner, name).load_state_dict(values)
        learner.seen.copy_(state["seen"])
        learner.old.copy_(state["old"])
        learner.has_old = state["has_old"]
        learner.step = state["step"]
        learner.generator.set_state(state["generator"])
        return learner
