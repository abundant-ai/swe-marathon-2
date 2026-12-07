"""Stationary shared image representation and angular classifier."""

import math

import torch
from torch import nn
from torch.nn import functional as F

from .wavelets import OrientationEnergy
from .kernels import KernelFeatures


def filter_bank(inputs, outputs, size, generator, highpass=False):
    weights = torch.randn(outputs, inputs, size, size, generator=generator)
    if highpass:
        weights = weights - weights.mean(dim=(-2, -1), keepdim=True)
    return F.normalize(weights.flatten(1), dim=1).reshape_as(weights)


def summarize(features, size, use_root=True):
    pooled = F.adaptive_avg_pool2d(features, (size, size)).flatten(1)
    if use_root:
        pooled = pooled.sign() * (pooled.abs() + 1e-6).sqrt()
    pooled = F.normalize(pooled, dim=1)
    return pooled


class Descriptor(nn.Module):
    """Combine local texture, contours and color in fixed spatial grids."""

    def __init__(self, channels, generator, compact, center=True):
        super().__init__()
        self.center = center
        self.register_buffer('fine', filter_bank(channels, 64, 5, generator, highpass=True))
        self.register_buffer('middle', filter_bank(128 + channels, 96, 3, generator))
        self.register_buffer('wide', filter_bank(96, 128, 3, generator))
        self.register_buffer('levels', torch.linspace(-0.7, 0.7, 8))
        self.register_buffer('orientations', torch.arange(8) * (math.pi / 4))
        dimension = channels * 48 + 8 * 16 + 128 * 16 + 96 * 16 + 128 * 5
        self.register_buffer('projection', torch.randn(dimension, compact, generator=generator)
                             / math.sqrt(compact))

    def forward(self, images):
        centered = images * 2 - 1
        mean = F.avg_pool2d(centered, 5, 1, 2, count_include_pad=False)
        square_mean = F.avg_pool2d(centered.square(), 5, 1, 2, count_include_pad=False)
        normalized = (centered - mean) * ((square_mean - mean.square()).clamp_min(0) + 0.04).rsqrt()
        edges = F.conv2d(normalized, self.fine, stride=2, padding=2)
        edges = torch.cat((edges.relu(), (-edges).relu()), dim=1)
        pooled = F.avg_pool2d(edges, 2)
        color = F.adaptive_avg_pool2d(centered, pooled.shape[-2:])
        middle = F.conv2d(torch.cat((pooled, color), dim=1), self.middle, padding=1).relu()
        wide = F.conv2d(middle, self.wide, stride=2, padding=1).relu()
        gray = centered.mean(dim=1, keepdim=True)
        horizontal = F.pad(gray[..., 2:] - gray[..., :-2], (1, 1, 0, 0))
        vertical = F.pad(gray[:, :, 2:] - gray[:, :, :-2], (0, 0, 1, 1))
        angles = self.orientations.view(1, -1, 1, 1)
        magnitude = (horizontal.square() + vertical.square() + 1e-8).sqrt()
        directional = (horizontal * angles.cos() + vertical * angles.sin()).abs()
        contours = (directional - 0.85 * magnitude).relu()
        levels = self.levels.view(1, 1, -1, 1, 1)
        smaller = F.avg_pool2d(centered, 2).unsqueeze(2)
        histogram = (1 - 4 * (smaller - levels).abs()).relu().flatten(1, 2)
        blocks = (
            0.45 * summarize(centered, 4, use_root=False),
            0.55 * summarize(histogram, 2),
            0.55 * summarize(contours, 4),
            0.8 * summarize(edges, 4),
            0.8 * summarize(middle, 4),
            0.55 * summarize(wide, 2),
            0.35 * summarize(wide, 1),
        )
        if self.center:
            blocks = tuple(block - block.mean(dim=1, keepdim=True) for block in blocks)
        return F.normalize(torch.cat(blocks, dim=1) @ self.projection, dim=1)


class Network(nn.Module):
    """A single gradient-trained output row per class."""

    def __init__(self, channels, outputs, seed, compact=768, center=True, wavelet_weight=0.0,
                 offset_limit=0.0, kernel_weight=0.0):
        super().__init__()
        initializer = torch.Generator().manual_seed(seed)
        self.descriptor = Descriptor(channels, initializer, compact, center)
        self.wavelet_weight = wavelet_weight
        self.orientation = None
        if wavelet_weight:
            initializer.manual_seed(seed + 290)
            self.orientation = OrientationEnergy(initializer)
            compact += self.orientation.output_size
        else:
            initializer.manual_seed(seed + 91)
        initial = 0.03 * F.normalize(torch.randn(outputs, compact, generator=initializer), dim=1)
        self.kernel = None
        if kernel_weight:
            self.kernel = KernelFeatures(compact, seed, kernel_weight)
            initial = F.pad(initial, (0, self.kernel.output_size))
        self.offset_limit = offset_limit
        if offset_limit:
            initial = F.pad(initial, (0, 1))
        self.readout = nn.Parameter(initial)

    def describe(self, images):
        features = self.descriptor(images)
        if self.orientation is not None:
            other = self.wavelet_weight * self.orientation(images)
            features = F.normalize(torch.cat((features, other), dim=1), dim=1)
        return self.kernel(features) if self.kernel is not None else features

    def forward(self, features):
        if self.offset_limit:
            directions = F.normalize(self.readout[:, :-1], dim=1)
            intercept = self.offset_limit * (4 * self.readout[:, -1]).tanh()
            return F.linear(features, directions) + intercept
        return F.linear(features, F.normalize(self.readout, dim=1))
