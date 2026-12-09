"""Shared conditional feature generator and weight-only teacher replay."""

from __future__ import annotations

import copy
import math
from typing import TYPE_CHECKING, Any

import torch
from torch import nn
from torch.nn import functional

if TYPE_CHECKING:
    from plasticity_retention_learner import Learner

Replayed = tuple[torch.Tensor, torch.Tensor] | tuple[None, None]


def multilayer(incoming: int, width: int, outgoing: int) -> nn.Sequential:
    """Build a perceptron with two hidden layers.

    Args:
        incoming: Size of the input.
        width: Size of both hidden layers.
        outgoing: Size of the output.

    Returns:
        The perceptron.
    """
    return nn.Sequential(
        nn.Linear(incoming, width),
        nn.LayerNorm(width),
        nn.SiLU(),
        nn.Linear(width, width),
        nn.SiLU(),
        nn.Linear(width, outgoing),
    )


def distance(left: torch.Tensor, right: torch.Tensor) -> torch.Tensor:
    """Measure the root-mean-square difference of paired rows.

    Args:
        left: Vectors, shape (batch, dimension).
        right: Vectors of the same shape.

    Returns:
        One smoothed distance per row, shape (batch,).
    """
    return (left - right).square().mean(dim=1).add(1e-5).sqrt()


def normalized(fake: torch.Tensor | None, fake_labels: torch.Tensor | None) -> Replayed:
    """Put generated vectors on the unit sphere, when any were generated.

    Args:
        fake: Generated vectors, or None.
        fake_labels: Their class indices, or None.

    Returns:
        The unit-length vectors and their labels, or a pair of None.
    """
    if fake is None:
        return None, None
    return functional.normalize(fake, dim=1), fake_labels


class ConditionalGenerator(nn.Module):
    """One class embedding, and the same encoder and decoder for every label."""

    def __init__(self, dimension: int, n_outputs: int) -> None:
        """Build the embedding, the encoder and the decoder.

        Args:
            dimension: Length of a feature vector.
            n_outputs: Number of classes.
        """
        super().__init__()
        self.latent_dim = 32
        self.embedding = nn.Embedding(n_outputs, 96)
        self.encoder = multilayer(dimension + 96, 384, 2 * self.latent_dim)
        self.decoder = multilayer(self.latent_dim + 96, 384, dimension)

    def decode(self, latent: torch.Tensor, labels: torch.Tensor) -> torch.Tensor:
        """Generate scaled feature vectors of the given classes.

        Args:
            latent: Latent codes, shape (batch, latent_dim).
            labels: Class indices, shape (batch,).

        Returns:
            Feature vectors at the generator's scale, shape (batch, dimension).
        """
        return self.decoder(torch.cat((self.embedding(labels), latent), dim=1)).float()

    def reconstruction_loss(
        self, features: torch.Tensor, labels: torch.Tensor, noise: torch.Tensor
    ) -> tuple[torch.Tensor, torch.Tensor]:
        """Compute the variational autoencoding loss of a batch.

        Args:
            features: Unit-length feature vectors, shape (batch, dimension).
            labels: Their class indices.
            noise: Standard normal draws, shape (batch, latent_dim).

        Returns:
            The loss, and the detached reconstruction residual at the
            generator's scale.
        """
        scaled_features = features * math.sqrt(features.shape[1])
        encoded = self.encoder(
            torch.cat((scaled_features, self.embedding(labels)), dim=1)
        )
        mean, log_variance = encoded.float().chunk(2, dim=1)
        log_variance = log_variance.clamp(-8, 5)
        latent = mean + noise * (0.5 * log_variance).exp()
        reconstructed = self.decode(latent, labels)
        kl = (mean.square() + log_variance.exp() - log_variance - 1).mean() * 0.5
        loss = functional.mse_loss(reconstructed, scaled_features) + 0.035 * kl
        return loss, (scaled_features - reconstructed).detach()


class EnergyGenerator(nn.Module):
    """Train a shared decoder by a proper scoring rule for random draws."""

    def __init__(self, dimension: int, n_outputs: int) -> None:
        """Build the embedding and the decoder.

        Args:
            dimension: Length of a feature vector.
            n_outputs: Number of classes.
        """
        super().__init__()
        self.latent_dim = 48
        self.embedding = nn.Embedding(n_outputs, 96)
        self.decoder = multilayer(self.latent_dim + 96, 384, dimension)

    def decode(self, latent: torch.Tensor, labels: torch.Tensor) -> torch.Tensor:
        """Generate scaled feature vectors of the given classes.

        Args:
            latent: Latent codes, shape (batch, latent_dim).
            labels: Class indices, shape (batch,).

        Returns:
            Feature vectors at the generator's scale, shape (batch, dimension).
        """
        return self.decoder(torch.cat((self.embedding(labels), latent), dim=1)).float()

    def energy_loss(
        self,
        features: torch.Tensor,
        labels: torch.Tensor,
        noise: torch.Tensor,
        second_noise: torch.Tensor,
    ) -> tuple[torch.Tensor, torch.Tensor]:
        """Compute the energy score of two draws per feature vector.

        Args:
            features: Unit-length feature vectors, shape (batch, dimension).
            labels: Their class indices.
            noise: Standard normal draws, shape (batch, latent_dim).
            second_noise: Independent draws of the same shape.

        Returns:
            The loss, and the detached residual of the first draw at the
            generator's scale.
        """
        target = features * math.sqrt(features.shape[1])
        draws = self.decode(torch.cat((noise, second_noise)), labels.repeat(2))
        first, second = draws.chunk(2)
        fitting = (distance(first, target) + distance(second, target)).mean() * 0.5
        diversity = distance(first, second).mean() * 0.5
        return fitting - diversity, (target - first).detach()


class ConditionalFlow(nn.Module):
    """Flow matching with an analytical skip for the isotropic Gaussian path."""

    def __init__(self, dimension: int, n_outputs: int) -> None:
        """Build the embedding and the velocity network.

        Args:
            dimension: Length of a feature vector.
            n_outputs: Number of classes.
        """
        super().__init__()
        self.dimension = dimension
        self.embedding = nn.Embedding(n_outputs, 96)
        self.velocity = multilayer(dimension + 96 + 4, 512, dimension)

    def forward(
        self, state: torch.Tensor, time: torch.Tensor, labels: torch.Tensor
    ) -> torch.Tensor:
        """Predict the velocity of a state on the path from noise to features.

        Args:
            state: Points on the path, shape (batch, dimension).
            time: Their times in [0, 1], shape (batch, 1).
            labels: Class indices, shape (batch,).

        Returns:
            Velocities, shape (batch, dimension).
        """
        phase = math.pi * time
        time_features = torch.cat(
            (time, time.square(), phase.sin(), phase.cos()), dim=1
        )
        base = state * (2 * time - 1) / (time.square() + (1 - time).square())
        conditioned = torch.cat((state, self.embedding(labels), time_features), dim=1)
        return base + self.velocity(conditioned).float()

    @torch.no_grad()
    def sample(
        self, state: torch.Tensor, labels: torch.Tensor, steps: int
    ) -> torch.Tensor:
        """Integrate noise to feature vectors with the midpoint rule.

        Args:
            state: Standard normal draws, shape (batch, dimension).
            labels: Class indices, shape (batch,).
            steps: Number of integration steps.

        Returns:
            Feature vectors at the generator's scale.
        """
        interval = 1 / steps
        for index in range(steps):
            time = state.new_full((state.shape[0], 1), index * interval)
            midpoint = state + (interval / 2) * self(state, time, labels)
            state = state + interval * self(midpoint, time + interval / 2, labels)
        return state


class FeatureReplay:
    """Generates features of earlier classes from one shared network.

    There are three copies of that network and none per task: the one being
    trained, a running average of its weights, and a teacher taken from the
    average each time new classes arrive. Only the teacher produces replay.
    """

    def __init__(self, learner: Learner) -> None:
        """Build the generator, its average, its frozen copy and its optimizer.

        Args:
            learner: The learner that owns the replay. Its configuration,
                network, stream specification, device and seen mask must
                already exist.
        """
        self.use_flow = bool(learner.config["feature_flow"])
        generator = ConditionalFlow if self.use_flow else ConditionalGenerator
        if learner.config["energy_generator"]:
            generator = EnergyGenerator
        self.model = generator(
            learner.network.encoder.dimension, learner.spec.n_outputs
        )
        self.model.to(learner.device)
        self.teacher = copy.deepcopy(self.model).requires_grad_(False)
        self.average = copy.deepcopy(self.model).requires_grad_(False)
        self.optimizer = torch.optim.AdamW(
            self.model.parameters(),
            lr=0.001,
            weight_decay=0.001,
            fused=learner.device.type == "cuda",
        )
        self.trained = torch.zeros_like(learner.seen)
        self.eligible = torch.zeros_like(learner.seen)
        self.has_old = False

    @torch.no_grad()
    def on_new_labels(self, active: torch.Tensor) -> None:
        """Copy the averaged generator to the teacher when a new class arrives.

        Args:
            active: Boolean mask of the classes of the current batch.
        """
        if not bool((active & ~self.trained).any()):
            return
        self.teacher.load_state_dict(self.average.state_dict())
        self.eligible.copy_(self.trained)
        self.has_old = bool(self.trained.any())
        self.trained.logical_or_(active)

    def step(
        self, learner: Learner, features: torch.Tensor, labels: torch.Tensor
    ) -> Replayed:
        """Train the generator on a batch and generate vectors of earlier classes.

        Args:
            learner: The learner that owns the replay.
            features: Unit-length feature vectors of the batch.
            labels: Their class indices.

        Returns:
            Unit-length generated vectors and their class indices, or a pair
            of None while the teacher holds no earlier class.
        """
        if self.use_flow:
            return self.flow_step(learner, features.detach(), labels)
        config = learner.config
        draws = learner.generator
        device = labels.device
        features = features.detach()
        batch = labels.numel()
        latent_dim = self.model.latent_dim
        noise = torch.randn((batch, latent_dim), device=device, generator=draws)
        fake = fake_labels = None
        with learner.precision():
            if isinstance(self.model, EnergyGenerator):
                second_noise = torch.randn(noise.shape, device=device, generator=draws)
                loss, residual = self.model.energy_loss(
                    features, labels, noise, second_noise
                )
            else:
                loss, residual = self.model.reconstruction_loss(features, labels, noise)
            if self.has_old:
                count = batch * config["replay_ratio"]
                fake_labels = torch.multinomial(
                    self.eligible.float(), count, replacement=True, generator=draws
                )
                latent = torch.randn(
                    (count, latent_dim), device=device, generator=draws
                )
                with torch.no_grad():
                    fake = self.teacher.decode(latent, fake_labels)
                    if learner.translator is not None:
                        scale = math.sqrt(fake.shape[1])
                        unit = functional.normalize(fake.float(), dim=1)
                        fake = learner.translator(unit) * scale
                distilled = self.model.decode(latent, fake_labels)
                distill_loss = functional.mse_loss(distilled, fake)
                loss = loss + config["generator_distill"] * distill_loss
                residual_scale = config["replay_residual"]
                if residual_scale:
                    rows = torch.randint(
                        batch, (count,), device=device, generator=draws
                    )
                    signs = torch.randint(2, (count, 1), device=device, generator=draws)
                    signs = signs * 2 - 1
                    fake = fake + residual_scale * signs * residual[rows]
        loss.backward()
        self.optimizer.step()
        self.optimizer.zero_grad(set_to_none=True)
        with torch.no_grad():
            for kept, new in zip(
                self.average.parameters(), self.model.parameters(), strict=True
            ):
                kept.lerp_(new, config["generator_average"])
        return normalized(fake, fake_labels)

    def flow_pair(
        self, data: torch.Tensor, draws: torch.Generator
    ) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
        """Draw a training point of flow matching for every vector.

        Args:
            data: Feature vectors at the generator's scale.
            draws: Source of the noise and the times.

        Returns:
            The points on the paths, their times, and the target velocities.
        """
        noise = torch.randn(data.shape, device=data.device, generator=draws)
        time = torch.rand((data.shape[0], 1), device=data.device, generator=draws)
        return torch.lerp(noise, data, time), time, data - noise

    def flow_step(
        self, learner: Learner, features: torch.Tensor, labels: torch.Tensor
    ) -> Replayed:
        """Train the flow on a batch and sample vectors of earlier classes.

        Args:
            learner: The learner that owns the replay.
            features: Detached unit-length feature vectors of the batch.
            labels: Their class indices.

        Returns:
            Unit-length generated vectors and their class indices, or a pair
            of None while the teacher holds no earlier class.
        """
        config = learner.config
        draws = learner.generator
        data = features * math.sqrt(features.shape[1])
        state, time, target = self.flow_pair(data, draws)
        fake = fake_labels = None
        with learner.precision():
            loss = functional.mse_loss(self.model(state, time, labels), target)
            if self.has_old:
                count = labels.numel() * config["replay_ratio"]
                fake_labels = torch.multinomial(
                    self.eligible.float(), count, replacement=True, generator=draws
                )
                noise = torch.randn(
                    (count, data.shape[1]), device=data.device, generator=draws
                )
                fake = self.teacher.sample(noise, fake_labels, config["feature_flow"])
                old_state, old_time, _ = self.flow_pair(fake, draws)
                with torch.no_grad():
                    old_target = self.teacher(old_state, old_time, fake_labels)
                old_velocity = self.model(old_state, old_time, fake_labels)
                distill_loss = functional.mse_loss(old_velocity, old_target)
                loss = loss + config["generator_distill"] * distill_loss
        loss.backward()
        self.optimizer.step()
        self.optimizer.zero_grad(set_to_none=True)
        return normalized(fake, fake_labels)

    def state_dict(self) -> dict[str, Any]:
        """Collect everything the replay carries between batches.

        Returns:
            Generator and teacher weights, optimizer state, and the class masks.
        """
        return {
            "model": self.model.state_dict(),
            "teacher": self.teacher.state_dict(),
            "average": self.average.state_dict(),
            "optimizer": self.optimizer.state_dict(),
            "eligible": self.eligible,
            "trained": self.trained,
            "has_old": self.has_old,
        }

    def load_state_dict(self, state: dict[str, Any]) -> None:
        """Restore what state_dict() collected.

        Args:
            state: A dictionary returned by state_dict().
        """
        self.model.load_state_dict(state["model"])
        self.teacher.load_state_dict(state["teacher"])
        self.average.load_state_dict(state["average"])
        self.optimizer.load_state_dict(state["optimizer"])
        self.eligible.copy_(state["eligible"])
        self.trained.copy_(state["trained"])
        self.has_old = state["has_old"]
