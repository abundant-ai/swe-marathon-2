"""Discriminative continual learning in a stationary feature space."""

from pathlib import Path

import torch
from plasticity_retention_runtime import StreamSpec

from . import checkpoint
from .network import Network
from .update import UpdateRule
from .weights import augment, reproject

__all__ = ["Learner"]


class Learner:
    """Train normalized class rows with a common angular ranking loss."""

    def __init__(self, spec: StreamSpec, seed: int, *, compact=768, center=True,
                 learning_rate=0.018, rule=None, wavelet_weight=0.92, offset_limit=0.24,
                 augmentation=False, kernel_weight=0.55) -> None:
        self.spec = spec
        self.seed = seed
        self.compact = compact
        self.center = center
        self.learning_rate = learning_rate
        self.rule = (UpdateRule(local_weight=0.45, past_rank=0.13, smooth_competition=True)
                     if rule is None else UpdateRule(**rule))
        self.generator = torch.Generator(device=spec.device).manual_seed(seed)
        self.wavelet_weight = wavelet_weight
        self.offset_limit = offset_limit
        self.kernel_weight = kernel_weight
        self.network = Network(spec.input_shape[0], spec.n_outputs, seed, compact, center,
                               wavelet_weight, offset_limit, kernel_weight).to(spec.device)
        self.optimizer = torch.optim.SGD([self.network.readout], lr=learning_rate)
        self.anchor = self.network.readout.detach().clone()
        self.seen = torch.zeros(spec.n_outputs, dtype=torch.bool, device=spec.device)
        self.visits = torch.zeros_like(self.seen, dtype=torch.long) if self.rule.early_margin else None
        self.use_augmentation = augmentation

    def observe(self, inputs: torch.Tensor, labels: torch.Tensor) -> None:
        classes = torch.arange(self.spec.n_outputs, device=inputs.device)
        target = labels[:, None] == classes
        present = target.any(dim=0)
        with torch.no_grad():
            if self.use_augmentation:
                inputs = augment(inputs, self.generator)
            descriptors = self.network.describe(inputs)
        self.optimizer.zero_grad(set_to_none=True)
        loss = self.rule.loss(self.network(descriptors), labels, target, present, self.seen,
                              self.network.readout, self.anchor, self.visits)
        loss.backward()
        self.optimizer.step()
        self.optimizer.zero_grad(set_to_none=True)
        with torch.no_grad():
            previous = self.seen & ~present if self.rule.trust_radius or self.rule.offset_radius else None
            reproject(self.network.readout, self.anchor, present, bool(self.offset_limit),
                      previous, self.rule.trust_radius, self.rule.offset_radius)
            self.seen.logical_or_(present)
            if self.visits is not None:
                self.visits.add_(target.sum(dim=0))

    @torch.no_grad()
    def predict(self, inputs: torch.Tensor) -> torch.Tensor:
        scores = self.network(self.network.describe(inputs))
        return scores.masked_fill(~self.seen, -2.0)

    def save(self, path: Path) -> None:
        checkpoint.save(self, path)

    @classmethod
    def load(cls, path: Path, spec: StreamSpec) -> "Learner":
        return checkpoint.load(cls, path, spec)
