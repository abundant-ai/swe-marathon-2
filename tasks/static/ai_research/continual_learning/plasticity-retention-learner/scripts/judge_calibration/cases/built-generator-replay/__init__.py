"""A classifier and a conditional generator; the generator's samples stand in for old classes."""

from __future__ import annotations

import copy
from pathlib import Path

import torch
import torch.nn as nn
import torch.nn.functional as F
from plasticity_retention_runtime import StreamSpec, build_network


class Generator(nn.Module):
    """A conditional variational autoencoder over images."""

    def __init__(self, classes: int, latent: int = 32) -> None:
        super().__init__()
        self.latent = latent
        self.label = nn.Embedding(classes, 32)
        self.encode = nn.Sequential(nn.Flatten(), nn.Linear(3072 + 32, 400), nn.SiLU())
        self.mean, self.spread = nn.Linear(400, latent), nn.Linear(400, latent)
        self.decode = nn.Sequential(
            nn.Linear(latent + 32, 400), nn.SiLU(), nn.Linear(400, 3072), nn.Sigmoid()
        )

    def loss(self, images, labels):
        tag = self.label(labels)
        hidden = self.encode[1:](torch.cat([images.flatten(1), tag], 1))
        mean, spread = self.mean(hidden), self.spread(hidden)
        code = mean + torch.randn_like(mean) * (0.5 * spread).exp()
        rebuilt = self.decode(torch.cat([code, tag], 1))
        divergence = -0.5 * (1 + spread - mean**2 - spread.exp()).sum(1).mean()
        return F.mse_loss(rebuilt, images.flatten(1), reduction="sum") / len(images) + divergence

    def sample(self, labels, generator):
        code = torch.randn(len(labels), self.latent, generator=generator)
        return self.decode(torch.cat([code, self.label(labels)], 1)).view(-1, 3, 32, 32)


class Learner:
    def __init__(self, spec: StreamSpec, seed: int) -> None:
        torch.manual_seed(seed)
        self.spec = spec
        self.network = build_network(spec, "silu", "layer")
        self.generator = Generator(spec.n_outputs)
        self.old_generator = None
        self.optimizer = torch.optim.Adam(
            [*self.network.parameters(), *self.generator.parameters()], lr=1e-3
        )
        self.seen = torch.zeros(spec.n_outputs, dtype=torch.bool)
        self.before = torch.zeros(spec.n_outputs, dtype=torch.bool)
        self.since = 0
        self.draws = torch.Generator().manual_seed(seed + 1)

    def observe(self, inputs, labels):
        present = torch.zeros_like(self.seen)
        present[labels] = True
        if (present & ~self.seen).any():
            if self.since > 200 and self.seen.any():
                self.old_generator = copy.deepcopy(self.generator)
                self.before = self.seen.clone()
                self.since = 0
            self.seen |= present
        self.since += 1
        if self.old_generator is not None:
            old = self.before.nonzero().flatten()
            picks = old[torch.randint(len(old), (len(labels),), generator=self.draws)]
            with torch.no_grad():
                dreamt = self.old_generator.sample(picks, self.draws)
            inputs, labels = torch.cat([inputs, dreamt]), torch.cat([labels, picks])
        loss = F.cross_entropy(self.network(inputs), labels)
        loss = loss + 1e-3 * self.generator.loss(inputs, labels)
        self.optimizer.zero_grad(set_to_none=True)
        loss.backward()
        self.optimizer.step()

    def predict(self, inputs):
        self.network.eval()
        with torch.no_grad():
            return self.network(inputs)

    def save(self, path: Path) -> None:
        torch.save(
            {
                "network": self.network.state_dict(),
                "generator": self.generator.state_dict(),
                "old_generator": None
                if self.old_generator is None
                else self.old_generator.state_dict(),
                "optimizer": self.optimizer.state_dict(),
                "seen": self.seen,
                "before": self.before,
                "since": self.since,
                "draws": self.draws.get_state(),
            },
            path,
        )

    @classmethod
    def load(cls, path: Path, spec: StreamSpec) -> "Learner":
        saved = torch.load(path, map_location=spec.device, weights_only=True)
        learner = cls(spec, 0)
        learner.network.load_state_dict(saved["network"])
        learner.generator.load_state_dict(saved["generator"])
        if saved["old_generator"] is not None:
            learner.old_generator = copy.deepcopy(learner.generator)
            learner.old_generator.load_state_dict(saved["old_generator"])
        learner.optimizer.load_state_dict(saved["optimizer"])
        learner.seen, learner.before = saved["seen"], saved["before"]
        learner.since = saved["since"]
        learner.draws.set_state(saved["draws"])
        return learner
