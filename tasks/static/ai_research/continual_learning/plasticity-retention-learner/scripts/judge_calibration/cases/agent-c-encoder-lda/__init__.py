"""A replay-free learner with a stable representation and plastic class readout."""

from copy import deepcopy
import math
from pathlib import Path

import torch
from torch.nn import functional as F

from plasticity_retention_runtime import StreamSpec

from . import checkpoint
from .network import SpatialContrastiveEncoder, average_weights, flip_features
from .sparse import SparseReadout
from .statistics import ScaleRegularized
from .updates import augment_twice, contrastive_step, optimizer_for

__all__ = ["Learner"]


class Learner:
    encoder_type = SpatialContrastiveEncoder
    statistics_type = ScaleRegularized
    augment_batch = staticmethod(augment_twice)
    training_step = staticmethod(contrastive_step)
    average = staticmethod(average_weights)

    def __init__(self, spec: StreamSpec, seed: int, *, training=True) -> None:
        self.spec = spec
        self.seed = seed
        self.generator = torch.Generator(device=spec.device).manual_seed(seed)
        with torch.random.fork_rng(devices=[]):
            torch.random.default_generator.manual_seed(seed)
            encoder = self.encoder_type(spec.input_shape[0], spec.n_outputs)
        self.encoder = encoder.to(device=spec.device, memory_format=torch.channels_last)
        self.encoder.eval().requires_grad_(False)
        self.student = deepcopy(self.encoder).train().requires_grad_(True) if training else None
        self.optimizer = optimizer_for(self.student) if training else None
        self.exposures = torch.zeros(spec.n_outputs, device=spec.device, dtype=torch.int64)
        self.statistics = self.statistics_type(spec.n_outputs, encoder.feature_size, spec.device)
        self.sparse_readout = None
        self.examples = 0
        self.next_fit = 0

    @torch.no_grad()
    def observe(self, inputs: torch.Tensor, labels: torch.Tensor) -> None:
        if labels.numel() == 0:
            return
        membership = F.one_hot(labels, self.spec.n_outputs).float()
        present = membership.sum(dim=0).long()
        novel = ((present > 0) & (self.exposures == 0)).any()
        if self.student is not None and self.examples >= 4096 and bool(novel):
            self.student = self.optimizer = None
        self.exposures.add_(present)
        if self.student is not None:
            images = self.augment_batch(inputs, self.generator)
            self.training_step(self.student, self.optimizer, images, labels, self.exposures > 0,
                               self.examples)
            self.average(self.encoder, self.student, min(1., max(0.012, 64 / (self.examples + 64))))
        else:
            images = inputs.contiguous(memory_format=torch.channels_last)
        self.examples += labels.numel()
        small_batch = labels.numel() < 8
        if self.student is not None and self.examples < 2048 and not small_batch:
            return
        if self.student is not None:
            images = inputs.contiguous(memory_format=torch.channels_last)
        with torch.autocast(inputs.device.type, dtype=torch.bfloat16, enabled=inputs.is_cuda):
            features = self._features(images)
        decay = math.exp(-labels.numel() / 12000) if self.student is not None else 1.
        self.statistics.update(features, membership, decay)
        if small_batch:
            if self.sparse_readout is None:
                self.sparse_readout = self._make_sparse_readout()
            self.sparse_readout.update(features, membership)
        if self.student is None and self.examples >= self.next_fit:
            self.statistics.fit()
            self.next_fit = self.examples + 512

    @torch.no_grad()
    def predict(self, inputs: torch.Tensor) -> torch.Tensor:
        images = inputs.contiguous(memory_format=torch.channels_last)
        if self.student is not None:
            return self.encoder(images).masked_fill(self.exposures == 0, -1e4)
        features = self._features(images)
        scores = self.statistics.scores(features)
        if self.sparse_readout is not None:
            scores = self.sparse_readout.merge(features, scores, self.statistics)
        return scores

    def _features(self, images):
        return flip_features(self.encoder, images)

    def _make_sparse_readout(self):
        return SparseReadout(self.encoder.feature_size, self.spec.n_outputs,
                             self.spec.device, self.seed)

    def save(self, path: Path) -> None:
        checkpoint.write(self, path)

    @classmethod
    def load(cls, path: Path, spec: StreamSpec) -> "Learner":
        return checkpoint.read(cls, path, spec)
