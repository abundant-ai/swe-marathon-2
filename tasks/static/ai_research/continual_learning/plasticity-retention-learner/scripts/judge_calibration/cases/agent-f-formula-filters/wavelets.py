"""Stationary orientation-energy branch."""

import math

import torch
from torch import nn
from torch.nn import functional as F


def make_filters():
    axis = torch.arange(-4, 5, dtype=torch.float32)
    vertical, horizontal = torch.meshgrid(axis, axis, indexing='ij')
    filters = []
    for scale in (0.9, 1.7, 2.6):
        for direction in range(6):
            angle = direction * math.pi / 6
            along = horizontal * math.cos(angle) + vertical * math.sin(angle)
            across = -horizontal * math.sin(angle) + vertical * math.cos(angle)
            envelope = torch.exp(-0.5 * ((along / scale).square() + (across / (1.45 * scale)).square()))
            phase = 1.9 * along / scale
            for oscillation in (phase.cos(), phase.sin()):
                kernel = envelope * oscillation
                filters.append(kernel - kernel.mean())
    weights = torch.stack(filters).unsqueeze(1)
    return F.normalize(weights.flatten(1), dim=1).reshape_as(weights)


class OrientationEnergy(nn.Module):
    output_size = 384

    def __init__(self, generator):
        super().__init__()
        self.register_buffer('filters', make_filters())
        dimension = 18 * (16 + 4 + 4 + 4) + 36 * 4
        mixing = torch.randn(dimension, self.output_size, generator=generator)
        self.register_buffer('mixing', mixing / math.sqrt(self.output_size))

    def forward(self, images):
        gray = (images * 2 - 1).mean(dim=1, keepdim=True)
        contrast = F.avg_pool2d(gray.square(), 5, 1, 2) - F.avg_pool2d(gray, 5, 1, 2).square()
        standardized = gray / (contrast.clamp_min(0) + 0.035).sqrt()
        response = F.conv2d(standardized, self.filters, padding=4)
        energy = response.unflatten(1, (18, 2)).square().sum(2).add(1e-6).sqrt()
        averaged = F.avg_pool2d(energy, 2).mean(dim=1, keepdim=True)
        second = F.conv2d(averaged, self.filters, padding=4).abs()
        blocks = (
            F.adaptive_avg_pool2d(energy, 4), F.adaptive_max_pool2d(energy, 2),
            F.adaptive_avg_pool2d((energy - 0.55).relu(), 2),
            F.adaptive_avg_pool2d((energy - 1.10).relu(), 2),
            F.adaptive_avg_pool2d(second, 2),
        )
        parts = []
        for block in blocks:
            flat = block.flatten(1).clamp_min(0).sqrt()
            parts.append(F.normalize(flat - flat.mean(dim=1, keepdim=True), dim=1))
        return F.normalize(torch.cat(parts, dim=1) @ self.mixing, dim=1)
