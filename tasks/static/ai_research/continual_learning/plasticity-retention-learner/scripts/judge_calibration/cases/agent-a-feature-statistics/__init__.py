"""Single-network continual learner with aggregate feature replay."""

from pathlib import Path

import torch
from plasticity_retention_runtime import StreamSpec, build_network

from . import checkpoint, update
from .replay import LandmarkStatistics
from .weights import configure_optimizer, feature_width

__all__ = ["Learner"]


class Learner:
    network: torch.nn.Module

    def __init__(self, spec: StreamSpec, seed: int) -> None:
        self.spec = spec
        device = torch.device(spec.device)
        with torch.random.fork_rng(devices=[]):
            torch.random.default_generator.manual_seed(seed)
            self.network = build_network(spec, **self.network_options)
        self.rng = torch.Generator(device=device).manual_seed(seed)
        self.statistics = self.make_statistics(spec.n_outputs, feature_width(self.network), device)
        self.optimizer = configure_optimizer(self.network, device)
        self.seen = torch.zeros(spec.n_outputs, device=device, dtype=torch.bool)
        self.logit_offset = torch.zeros_like(self.network.head.bias)
        self.bias_level = self.logit_offset.new_zeros(())
        self.step = 0

    @property
    def network_options(self):
        return {"activation": "gelu", "normalization": "layer"}

    @property
    def warmup(self):
        return 320

    @property
    def replay_size(self):
        return 128

    @property
    def adjust(self):
        return -1.

    def make_statistics(self, classes, width, device):
        return LandmarkStatistics(classes, width, device, log_space=True)

    @property
    def replay_weight(self):
        return 1.

    @property
    def translation(self):
        return 2

    @property
    def local_fraction(self):
        return 0.9

    @property
    def replay_current(self):
        return True

    @property
    def recent_bias(self):
        return 1.8

    @property
    def bias_target(self):
        return 0.

    def observe(self, inputs: torch.Tensor, labels: torch.Tensor) -> None:
        with torch.backends.cudnn.flags(benchmark=False, deterministic=True):
            update.observe(self, inputs, labels)

    def save(self, path: Path) -> None:
        checkpoint.save(self, path)

    @classmethod
    def load(cls, path: Path, spec: StreamSpec) -> "Learner":
        return checkpoint.load(cls, path, spec)
