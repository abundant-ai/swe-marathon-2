"""Single-network continual learner."""

from pathlib import Path

import torch
from plasticity_retention_runtime import StreamSpec

from . import checkpoint
from .replay import Replay
from .update import train_step
from .weights import activate_classes, initialize, pull_toward_initial, suppress_unseen

__all__ = ['Learner']


class Learner:
    """Class-incremental replay with an unmodified single-head runtime network."""

    network: torch.nn.Module

    def __init__(self, spec: StreamSpec, seed: int, *, config=None) -> None:
        self.config = dict(activation='silu', normalization='layer', codec='dctq',
                           replay=128, steps=3, lr=0.002, augment=0.75, prior=0.0,
                           pull=0.000075, amp=True, gate=True, current_aux=0.0, aug_keep=0.12,
                           mixup=0.0, compress_current=0.0, dynamic=True)
        self.config.update(config or {})
        self.spec = spec
        self.seed = seed
        self.network_options = {key: self.config[key] for key in ('activation', 'normalization')}
        self.network = initialize(spec, seed, self.network_options)
        self.reference = ([parameter.detach().clone() for parameter in self.network.parameters()]
                          if self.config['pull'] else ())
        self.generator = torch.Generator(device=spec.device).manual_seed(seed ^ 0x686c2)
        self.optimizer = torch.optim.AdamW(self.network.parameters(), lr=self.config['lr'],
                                           weight_decay=0.01, fused=torch.device(spec.device).type == 'cuda')
        network_bytes = sum(tensor.numel() * tensor.element_size() for tensor in self.network.state_dict().values())
        parameter_bytes = sum(tensor.numel() * tensor.element_size() for tensor in self.network.parameters())
        budget = spec.state_limit_bytes - network_bytes - 2 * parameter_bytes - 64 * 1024
        self.memory = Replay(spec, budget, seed, self.config['codec'], self.config['dynamic'])
        self.seen = torch.zeros(spec.n_outputs, dtype=torch.bool, device=spec.device)
        self.batches = 0

    def observe(self, inputs: torch.Tensor, labels: torch.Tensor) -> None:
        """Store novel stream examples and update the network on replay and live data."""
        if not labels.numel():
            return
        self.network.train()
        counts = torch.zeros_like(self.seen, dtype=torch.float32).scatter_add_(
            0, labels, torch.ones_like(labels, dtype=torch.float32))
        present = counts > 0
        if self.config['gate']:
            activate_classes(self.network, present & ~self.seen)
        self.seen.logical_or_(present)
        if self.config['replay']:
            self.memory.resize(self.seen)
        has_replay = self.config['replay'] and self.memory.capacity
        if has_replay:
            self.memory.insert(inputs, labels)
            probabilities = self.seen.float()
            prior = counts + self.config['replay'] * probabilities / probabilities.sum()
            if self.config['compress_current']:
                restored = self.memory.codec.decode(self.memory.codec.encode(inputs))
                selected = torch.rand((len(labels), 1, 1, 1), device=inputs.device,
                                      generator=self.generator) < self.config['compress_current']
                inputs = torch.where(selected, restored, inputs)
        else:
            prior = self.seen.float()
        prior = torch.where(self.seen, prior.clamp_min(1e-6).log() * self.config['prior'], -1e4)
        for _ in range(self.config['steps']):
            if has_replay:
                replay_images, replay_labels = self.memory.sample(self.config['replay'], probabilities, self.generator)
                images = torch.cat((inputs, replay_images))
                targets = torch.cat((labels, replay_labels))
            else:
                images, targets = inputs, labels
            train_step(self.network, self.optimizer, images, targets, prior, self.generator,
                       self.config, len(labels), present)
            if self.reference:
                pull_toward_initial(self.network, self.reference, self.config['pull'])
        if self.config['gate']:
            suppress_unseen(self.network, self.seen)
        self.batches += 1

    def save(self, path: Path) -> None:
        """Serialize all learned and stochastic state to a weights-only file."""
        checkpoint.write(self, path)

    @classmethod
    def load(cls, path: Path, spec: StreamSpec) -> 'Learner':
        """Restore the state needed to resume at the next stream batch."""
        return checkpoint.read(cls, path, spec)
