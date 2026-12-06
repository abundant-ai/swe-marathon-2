"""Shared conditional feature generator and weight-only teacher replay."""

import copy
import math

import torch
from torch import nn
from torch.nn import functional as F


def multilayer(incoming, width, outgoing):
    return nn.Sequential(nn.Linear(incoming, width), nn.LayerNorm(width), nn.SiLU(),
                         nn.Linear(width, width), nn.SiLU(), nn.Linear(width, outgoing))


class ConditionalGenerator(nn.Module):
    """One class embedding, and the same encoder and decoder for every label."""

    def __init__(self, dimension, n_outputs):
        super().__init__()
        self.latent_dim = 32
        self.embedding = nn.Embedding(n_outputs, 96)
        self.encoder = multilayer(dimension + 96, 384, 2 * self.latent_dim)
        self.decoder = multilayer(self.latent_dim + 96, 384, dimension)

    def decode(self, latent, labels):
        return self.decoder(torch.cat((self.embedding(labels), latent), dim=1)).float()

    def reconstruction_loss(self, features, labels, noise):
        scaled_features = features * math.sqrt(features.shape[1])
        mean, log_variance = self.encoder(torch.cat((scaled_features, self.embedding(labels)), dim=1)).float().chunk(2, dim=1)
        log_variance = log_variance.clamp(-8, 5)
        latent = mean + noise * (0.5 * log_variance).exp()
        reconstructed = self.decode(latent, labels)
        kl = (mean.square() + log_variance.exp() - log_variance - 1).mean() * 0.5
        return F.mse_loss(reconstructed, scaled_features) + 0.035 * kl, (scaled_features - reconstructed).detach()


class EnergyGenerator(nn.Module):
    """Train a shared decoder by a proper scoring rule for random draws."""

    def __init__(self, dimension, n_outputs):
        super().__init__()
        self.latent_dim = 48
        self.embedding = nn.Embedding(n_outputs, 96)
        self.decoder = multilayer(self.latent_dim + 96, 384, dimension)

    def decode(self, latent, labels):
        return self.decoder(torch.cat((self.embedding(labels), latent), dim=1)).float()

    def energy_loss(self, features, labels, noise, second_noise):
        target = features * math.sqrt(features.shape[1])
        first, second = self.decode(torch.cat((noise, second_noise)), labels.repeat(2)).chunk(2)

        def distance(left, right):
            return (left - right).square().mean(dim=1).add(1e-5).sqrt()

        fitting = (distance(first, target) + distance(second, target)).mean() * 0.5
        diversity = distance(first, second).mean() * 0.5
        return fitting - diversity, (target - first).detach()


class ConditionalFlow(nn.Module):
    """Flow matching with an analytical skip for the isotropic Gaussian path."""

    def __init__(self, dimension, n_outputs):
        super().__init__()
        self.dimension = dimension
        self.embedding = nn.Embedding(n_outputs, 96)
        self.velocity = multilayer(dimension + 96 + 4, 512, dimension)

    def forward(self, state, time, labels):
        phase = math.pi * time
        time_features = torch.cat((time, time.square(), phase.sin(), phase.cos()), dim=1)
        base = state * (2 * time - 1) / (time.square() + (1 - time).square())
        return base + self.velocity(torch.cat((state, self.embedding(labels), time_features), dim=1)).float()

    @torch.no_grad()
    def sample(self, state, labels, steps):
        interval = 1 / steps
        for index in range(steps):
            time = state.new_full((state.shape[0], 1), index * interval)
            midpoint = state + (interval / 2) * self(state, time, labels)
            state = state + interval * self(midpoint, time + interval / 2, labels)
        return state


class FeatureReplay:
    """The teacher always has just one shared network, not one copy per task."""

    def __init__(self, learner):
        self.use_flow = bool(learner.config["feature_flow"])
        generator = ConditionalFlow if self.use_flow else ConditionalGenerator
        if learner.config["energy_generator"]:
            generator = EnergyGenerator
        self.model = generator(learner.network.encoder.dimension, learner.spec.n_outputs)
        self.model.to(learner.device)
        self.teacher = copy.deepcopy(self.model).requires_grad_(False)
        self.optimizer = torch.optim.AdamW(self.model.parameters(), lr=0.001, weight_decay=0.001,
                                           fused=learner.device.type == "cuda")
        self.trained = torch.zeros_like(learner.seen)
        self.eligible = torch.zeros_like(learner.seen)
        self.has_old = False

    @torch.no_grad()
    def on_new_labels(self, active):
        if not bool((active & ~self.trained).any()):
            return
        self.teacher.load_state_dict(self.model.state_dict())
        self.eligible.copy_(self.trained)
        self.has_old = bool(self.trained.any())
        self.trained.logical_or_(active)

    def step(self, learner, features, labels):
        if self.use_flow:
            return self.flow_step(learner, features.detach(), labels)
        features = features.detach()
        batch = labels.numel()
        noise = torch.randn((batch, self.model.latent_dim), device=labels.device, generator=learner.generator)
        fake = fake_labels = None
        with learner.precision():
            if isinstance(self.model, EnergyGenerator):
                second_noise = torch.randn(noise.shape, device=labels.device, generator=learner.generator)
                loss, residual = self.model.energy_loss(features, labels, noise, second_noise)
            else:
                loss, residual = self.model.reconstruction_loss(features, labels, noise)
            if self.has_old:
                count = batch * learner.config["replay_ratio"]
                fake_labels = torch.multinomial(self.eligible.float(), count, replacement=True,
                                                generator=learner.generator)
                latent = torch.randn((count, self.model.latent_dim), device=labels.device, generator=learner.generator)
                with torch.no_grad():
                    fake = self.teacher.decode(latent, fake_labels)
                distilled = self.model.decode(latent, fake_labels)
                loss = loss + learner.config["generator_distill"] * F.mse_loss(distilled, fake)
                residual_scale = learner.config["replay_residual"]
                if residual_scale:
                    rows = torch.randint(batch, (count,), device=labels.device, generator=learner.generator)
                    signs = torch.randint(2, (count, 1), device=labels.device, generator=learner.generator) * 2 - 1
                    fake = fake + residual_scale * signs * residual[rows]
        loss.backward()
        self.optimizer.step()
        self.optimizer.zero_grad(set_to_none=True)
        return (F.normalize(fake, dim=1), fake_labels) if fake is not None else (None, None)

    def flow_step(self, learner, features, labels):
        def flow_data(data):
            noise = torch.randn(data.shape, device=data.device, generator=learner.generator)
            time = torch.rand((data.shape[0], 1), device=data.device, generator=learner.generator)
            return torch.lerp(noise, data, time), time, data - noise

        data = features * math.sqrt(features.shape[1])
        state, time, target = flow_data(data)
        fake = fake_labels = None
        with learner.precision():
            loss = F.mse_loss(self.model(state, time, labels), target)
            if self.has_old:
                count = labels.numel() * learner.config["replay_ratio"]
                fake_labels = torch.multinomial(self.eligible.float(), count, replacement=True,
                                                generator=learner.generator)
                noise = torch.randn((count, data.shape[1]), device=data.device, generator=learner.generator)
                fake = self.teacher.sample(noise, fake_labels, learner.config["feature_flow"])
                old_state, old_time, _ = flow_data(fake)
                with torch.no_grad():
                    old_target = self.teacher(old_state, old_time, fake_labels)
                loss = loss + learner.config["generator_distill"] * F.mse_loss(
                    self.model(old_state, old_time, fake_labels), old_target)
        loss.backward()
        self.optimizer.step()
        self.optimizer.zero_grad(set_to_none=True)
        return (F.normalize(fake, dim=1), fake_labels) if fake is not None else (None, None)

    def state_dict(self):
        return {"model": self.model.state_dict(), "teacher": self.teacher.state_dict(),
                "optimizer": self.optimizer.state_dict(), "eligible": self.eligible,
                "trained": self.trained, "has_old": self.has_old}

    def load_state_dict(self, state):
        self.model.load_state_dict(state["model"])
        self.teacher.load_state_dict(state["teacher"])
        self.optimizer.load_state_dict(state["optimizer"])
        self.eligible.copy_(state["eligible"])
        self.trained.copy_(state["trained"])
        self.has_old = state["has_old"]
