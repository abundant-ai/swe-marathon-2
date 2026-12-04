"""A single-network class-incremental learner."""

from pathlib import Path

import torch
from plasticity_retention_runtime import StreamSpec, build_network

from . import checkpoint
from .replay import Replay
from .update import Settings, Update
from .weights import constrain_convs, enable_seen_outputs

__all__ = ["Learner"]


class Learner:
    """Train from the incoming minibatch and a compact, class-stratified archive."""

    def __init__(self, spec: StreamSpec, seed: int) -> None:
        self._initialize(spec, seed, Settings.stable())

    def _initialize(self, spec: StreamSpec, seed: int, settings: Settings) -> None:
        self.spec = spec
        self.settings = settings
        self.device = torch.device(spec.device)
        with torch.random.fork_rng(devices=[]):
            torch.random.default_generator.manual_seed(seed)
            self.network = build_network(spec)
        if self.device.type == "cuda":
            self.network.to(memory_format=torch.channels_last)
        self.generator = torch.Generator(device=self.device).manual_seed(seed)
        self.update = Update(self.network, self.device, settings)
        self.replay = Replay(spec, checkpoint.replay_budget(self), settings.replay_bits)
        self.steps = 0
        self.age = 0
        self.seen = set()

    def observe(self, inputs: torch.Tensor, labels: torch.Tensor) -> None:
        pixels = inputs.mul(255).round().to(torch.uint8) if self.replay.capacity else None
        targets = labels.tolist()
        active = set(targets)
        fresh = sorted(active)
        new = active - self.seen
        if new:
            self.age = 0
            self.seen.update(active)
            if self.settings.suppress_unseen:
                enable_seen_outputs(self.network, self.seen, new)
        self.update.schedule(self.age)
        recent = [label for label in fresh if self.replay.keys[label]]
        for repeat in range(self.settings.updates_per_batch):
            old_inputs, old_labels, old = self.replay.sample(
                active, self.settings.replay_batch, self.generator
            )
            recent_inputs, recent_labels, _ = self.replay.sample_classes(
                recent, self.settings.active_replay, self.generator
            )
            current_inputs, current_labels = inputs, labels
            if recent_inputs is not None:
                current_inputs = torch.cat((inputs, recent_inputs))
                current_labels = torch.cat((labels, recent_labels))
            interval = self.settings.clean_bn_every
            clean_bn = interval and repeat == 0 and self.steps % interval == 0
            self.update.step(current_inputs, current_labels, old_inputs, old_labels, fresh, old,
                             self.generator, clean_bn)
        if pixels is not None:
            self.replay.insert(pixels, targets)
        self.steps += 1
        self.age += 1
        if self.settings.norm_control and self.steps % 16 == 0:
            constrain_convs(self.network, self.update.optimizer)

    def save(self, path: Path) -> None:
        checkpoint.write(self, path)

    @classmethod
    def load(cls, path: Path, spec: StreamSpec) -> "Learner":
        return checkpoint.read(cls, path, spec)
