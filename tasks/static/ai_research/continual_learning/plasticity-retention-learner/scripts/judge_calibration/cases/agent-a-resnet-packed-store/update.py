"""Augmentation, prior-adjusted cross-entropy and the optimizer step."""

from dataclasses import dataclass
import math

import torch
from torch.nn import functional as F


@dataclass(frozen=True)
class Settings:
    replay_batch: int = 64
    replay_bits: int = 4
    learning_rate: float = 0.001
    weight_decay: float = 0.03
    prior_strength: float = 1.0
    logit_margin: float = 0.0
    old_weight: float = 1.0
    augmentation: bool = True
    norm_control: bool = True
    replay_fraction: float = 1.0
    updates_per_batch: int = 1
    active_replay: int = 0
    decay_steps: float = 0.0
    learning_rate_floor: float = 0.3
    suppress_unseen: bool = False
    active_clean_fraction: float = 0.0
    old_color_strength: float = 0.0
    clean_bn_every: int = 0

    @classmethod
    def stable(cls) -> "Settings":
        return cls(suppress_unseen=True, norm_control=False, decay_steps=180,
                   replay_batch=128, active_replay=24, logit_margin=0.5)


def augment(inputs: torch.Tensor, generator: torch.Generator) -> torch.Tensor:
    batch, _, height, width = inputs.shape
    random = torch.rand((batch, 6), device=inputs.device, generator=generator)
    rows = torch.arange(height, device=inputs.device)[None, :, None]
    cols = torch.arange(width, device=inputs.device)[None, None, :]
    row = rows + (random[:, 0, None, None] * 9).long() - 4
    col = torch.where(random[:, 2, None, None] < 0.5, cols, width - 1 - cols)
    col = col + (random[:, 1, None, None] * 9).long() - 4
    row = torch.minimum(row.abs(), 2 * height - 2 - row)
    col = torch.minimum(col.abs(), 2 * width - 2 - col)
    images = inputs.permute(0, 2, 3, 1)[torch.arange(batch, device=inputs.device)[:, None, None], row, col]
    keep = ((rows - random[:, 3, None, None] * height).abs() >= 4) | (
        (cols - random[:, 4, None, None] * width).abs() >= 4
    ) | (random[:, 5, None, None] < 0.25)
    return torch.where(keep[..., None], images, 0.5).permute(0, 3, 1, 2)


def adjusted_loss(logits, labels, fresh, old, count, settings):
    bias = logits.new_full((logits.shape[1],), -1e4, dtype=torch.float32)
    bias[fresh] = 0
    if old:
        ratio = ((len(labels) - count) / len(old)) / (count / len(fresh))
        bias[old] = math.log(ratio) * settings.prior_strength - settings.logit_margin
    losses = F.cross_entropy(logits.float() + bias, labels, reduction="none")
    if not old:
        return losses.mean()
    return (losses[:count].sum() + settings.old_weight * losses[count:].sum()) / (
        count + settings.old_weight * (len(labels) - count)
    )


def jitter_color(inputs, strength, generator):
    noise = torch.rand((len(inputs), 3, 1, 1), device=inputs.device, generator=generator)
    brightness, contrast, saturation = (noise - 0.5).split(1, dim=1)
    gray = inputs.mean(dim=1, keepdim=True)
    saturated = inputs + (inputs - gray) * (0.8 * strength * saturation)
    return ((saturated - 0.5) * (1 + 0.6 * strength * contrast)
            + 0.5 + 0.16 * strength * brightness).clamp_(0, 1)


class Update:
    def __init__(self, network, device, settings):
        self.network = network
        self.settings = settings
        self.device = device
        self.norms = tuple(layer for layer in network.modules() if isinstance(layer, torch.nn.BatchNorm2d))
        if settings.clean_bn_every:
            for norm in self.norms:
                norm.momentum = 0.0
        self.optimizer = torch.optim.AdamW(network.parameters(), lr=settings.learning_rate,
                                           betas=(0.9, 0.99), weight_decay=settings.weight_decay,
                                           fused=device.type == "cuda")

    def schedule(self, age: int) -> None:
        if not self.settings.decay_steps:
            return
        floor = self.settings.learning_rate_floor
        ratio = floor + (1 - floor) * math.exp(-age / self.settings.decay_steps)
        self.optimizer.param_groups[0]["lr"] = self.settings.learning_rate * ratio

    def step(self, inputs, labels, old_inputs, old_labels, fresh, old, generator, clean_bn=False):
        self.network.train()
        count = len(labels)
        if old_inputs is not None:
            inputs = torch.cat((inputs, old_inputs))
            labels = torch.cat((labels, old_labels))
        else:
            old = []
        clean_inputs = inputs if clean_bn else None
        if self.settings.augmentation:
            augmented = augment(inputs, generator)
            active, historical = augmented[:count], augmented[count:]
            if self.settings.active_clean_fraction:
                clean = torch.rand((count, 1, 1, 1), device=self.device, generator=generator)
                clean = clean < self.settings.active_clean_fraction
                active = torch.where(clean, inputs[:count], active)
            if old and self.settings.old_color_strength:
                historical = jitter_color(historical, self.settings.old_color_strength, generator)
            inputs = torch.cat((active, historical)) if (self.settings.active_clean_fraction or (
                old and self.settings.old_color_strength)) else augmented
        inputs = inputs.contiguous(memory_format=torch.channels_last)
        self.optimizer.zero_grad(set_to_none=True)
        with torch.autocast(self.device.type, dtype=torch.bfloat16, enabled=self.device.type == "cuda"):
            logits = self.network(inputs)
        loss = adjusted_loss(logits, labels, fresh, old, count, self.settings)
        loss.backward()
        self.optimizer.step()
        if clean_inputs is not None:
            self.update_clean_statistics(clean_inputs)

    @torch.no_grad()
    def update_clean_statistics(self, inputs):
        for norm in self.norms:
            norm.momentum = 0.2
        try:
            inputs = inputs.contiguous(memory_format=torch.channels_last)
            with torch.autocast(self.device.type, dtype=torch.bfloat16, enabled=self.device.type == "cuda"):
                self.network(inputs)
        finally:
            for norm in self.norms:
                norm.momentum = 0.0
