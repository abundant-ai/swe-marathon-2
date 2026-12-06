"""Continual classification with shared gradient-trained weights."""

from contextlib import nullcontext
from pathlib import Path

import torch
from torch.nn import functional as F

from plasticity_retention_runtime import StreamSpec

from .checkpoint import load_learner, save_learner
from .network import Classifier
from .replay import FeatureReplay
from .update import train_batch

__all__ = ["Learner"]


class Learner:
    def __init__(self, spec: StreamSpec, seed: int, *, config=None) -> None:
        self.spec = spec
        self.device = torch.device(spec.device)
        self.config = {"warm_classes": 2, "global_weight": 0.5, "augment": True,
                       "contrast": 0.65, "multiscale": True, "fast": True,
                       "old_row_rate": 0.0, "local_weight": 1.0, "margin": 2.0,
                       "replay_ratio": 2, "generator_distill": 3.0, "replay_weight": 1.0,
                       "readout_width": 0, "burn_examples": 4800, "replay_old_rate": 0.2,
                       "replay_real_mass": 0.45, "pyramid": False, "head_rate": 0.012,
                       "feature_flow": 0, "replay_residual": 0.0, "replay_fake_margin": 0.0,
                       "balance": 0.32, "flip_prediction": False, "energy_generator": True,
                       "readout_rate": 0.001, "readout_scale": 0.7}
        if config is not None:
            self.config.update(config)
        with torch.random.fork_rng(devices=[]):
            torch.random.default_generator.manual_seed(seed)
            self.network = Classifier(spec.input_shape, spec.n_outputs, self.config)
            self.seen = torch.zeros(spec.n_outputs, device=self.device, dtype=torch.bool)
            self.replay = FeatureReplay(self) if self.config["replay_ratio"] else None
        self.network.to(device=self.device, memory_format=torch.channels_last)
        with torch.no_grad():
            self.network.head.weight.copy_(F.normalize(self.network.head.weight, dim=1))
        self.generator = torch.Generator(device=self.device).manual_seed(seed)
        self.frozen = False
        self.examples = 0
        trainable = list(self.network.encoder.parameters())
        if self.network.contrast is not None:
            trainable.extend(self.network.contrast.parameters())
        self.optimizer = torch.optim.AdamW(trainable, lr=0.001, weight_decay=0.01,
                                           fused=self.device.type == "cuda")
        self.readout_optimizer = None
        if self.network.readout is not None:
            self.readout_optimizer = torch.optim.AdamW(self.network.readout.parameters(), lr=self.config["readout_rate"],
                                                       weight_decay=0.01, fused=self.device.type == "cuda")
        if self.config["warm_classes"] == 0:
            self.freeze_encoder()

    def precision(self):
        if self.device.type == "cuda":
            return torch.autocast("cuda", dtype=torch.bfloat16)
        return nullcontext()

    def freeze_encoder(self):
        self.network.encoder.requires_grad_(False)
        self.optimizer = None
        self.frozen = True

    def observe(self, inputs: torch.Tensor, labels: torch.Tensor) -> None:
        train_batch(self, inputs, labels)
        self.examples += labels.numel()

    @torch.no_grad()
    def predict(self, inputs: torch.Tensor) -> torch.Tensor:
        features = self.network.encoder(inputs.contiguous(memory_format=torch.channels_last))
        scores = self.network.score(self.network.transform(features))
        if self.config["flip_prediction"]:
            reflected = inputs.flip(-1).contiguous(memory_format=torch.channels_last)
            features = self.network.encoder(reflected)
            scores = 0.5 * (scores + self.network.score(self.network.transform(features)))
        return scores.masked_fill(self.seen.any() & ~self.seen, -2.0)

    def save(self, path: Path) -> None:
        save_learner(self, path)

    @classmethod
    def load(cls, path: Path, spec: StreamSpec) -> "Learner":
        return load_learner(cls, path, spec)
