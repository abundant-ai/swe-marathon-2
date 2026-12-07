"""Seeded multiband nonlinear features, with no fitted image statistics."""

import math

import torch
from torch import nn
from torch.nn import functional as F


class KernelFeatures(nn.Module):
    output_size = 768

    def __init__(self, width, seed, strength):
        super().__init__()
        generator = torch.Generator().manual_seed(seed + 390)
        projection = torch.randn(width, self.output_size, generator=generator)
        scales = torch.linspace(0.5, 1.5, self.output_size) * 2.1
        phase = torch.rand(self.output_size, generator=generator) * (2 * math.pi)
        self.register_buffer('projection', projection * scales)
        self.register_buffer('phase', phase)
        self.strength = strength

    def forward(self, features):
        periodic = (features @ self.projection + self.phase).cos()
        joined = torch.cat((features, self.strength * F.normalize(periodic, dim=1)), dim=1)
        return F.normalize(joined, dim=1)
