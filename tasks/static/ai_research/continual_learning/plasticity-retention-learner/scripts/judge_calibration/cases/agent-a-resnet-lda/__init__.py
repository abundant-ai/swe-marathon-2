"""A continual ResNet-18 learner with a statistical shared classifier."""

from pathlib import Path

import torch
from plasticity_retention_runtime import StreamSpec, build_network

from .checkpoint import read_checkpoint, save_checkpoint
from .statistics import ClassMoments
from .updates import bootstrap_step, observe_features
from .weights import write_head

__all__ = ["Learner"]


class Learner:
    network: torch.nn.Module

    def __init__(self, spec: StreamSpec, seed: int) -> None:
        self.spec = spec
        self.device = torch.device(spec.device)
        self.settings = dict(warmup=480, spatial=1.5, recency=3.0, shrinkage=0.15,
                             views=2, head_interval=8, lr=0.06, fine_spatial=True, bootstrap_steps=3)
        with torch.random.fork_rng(devices=[]):
            torch.random.default_generator.manual_seed(seed)
            self.network = build_network(spec)
        self.network.to(memory_format=torch.channels_last)
        self.rng = torch.Generator(device=self.device).manual_seed(seed + 101)
        self.step = 0
        self.optimizer = torch.optim.SGD(self.network.parameters(), lr=self.settings["lr"],
                                         momentum=0.9, weight_decay=0.0005,
                                         fused=self.device.type == "cuda")
        self.moments = ClassMoments(spec.n_outputs, self.network.head.in_features, spec.device)

    def observe(self, inputs: torch.Tensor, labels: torch.Tensor) -> None:
        inputs = inputs.contiguous(memory_format=torch.channels_last)
        if self.step < self.settings["warmup"]:
            self.network.train()
            for _ in range(self.settings["bootstrap_steps"]):
                bootstrap_step(self.network, self.optimizer, self.rng, self.settings, self.step, inputs, labels)
        else:
            self._assimilate(inputs, labels)
        self.step += 1

    @torch.no_grad()
    def _assimilate(self, inputs, labels):
        self.optimizer = None
        self.network.eval()
        features, targets = observe_features(self.network, inputs, labels, self.settings["views"])
        self.moments.update(features, targets)
        if self.step % self.settings["head_interval"] == 0:
            weight, bias = self.moments.linear_discriminant(self.settings["shrinkage"])
            if recency := self.settings["recency"]:
                classes = torch.arange(self.spec.n_outputs, device=self.device)
                recent = classes // 5 == labels.max() // 5
                bias = bias + recency * recent * (self.moments.counts > 0)
            write_head(self.network.head, weight, bias)

    def save(self, path: Path) -> None:
        save_checkpoint(path, self)

    @classmethod
    def load(cls, path: Path, spec: StreamSpec) -> "Learner":
        state = read_checkpoint(path)
        learner = cls(spec, seed=0)
        learner.network.load_state_dict(state["network"])
        learner.settings = state["settings"]
        learner.step = state["step"]
        learner.rng.set_state(state["rng"])
        learner.moments.load_state_dict(state["moments"])
        if state["optimizer"] is None:
            learner.optimizer = None
            learner.network.eval()
        else:
            learner.optimizer.load_state_dict(state["optimizer"])
        return learner
