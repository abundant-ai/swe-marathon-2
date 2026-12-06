"""Seeded convolutional features in a coordinate system that never drifts."""

import torch
from torch import nn
from torch.nn import functional as F


def random_filters(shape, generator, dc=1.0):
    """Random unit filters with optional attenuation of the spatial DC term."""
    weights = torch.randn(shape, generator=generator)
    weights -= (1.0 - dc) * weights.mean((-1, -2), keepdim=True)
    return F.normalize(weights.flatten(1), dim=1).view(shape)


def patch_whitener(images, size, stride, center=0.5, power=0.32):
    """Fit a regularized patch transform using only pooled patch scatter."""
    patches = F.unfold(images.float() - center, size, padding=size // 2, stride=stride)
    patches = patches.transpose(1, 2).reshape(-1, patches.shape[1])
    scatter = patches.T @ patches / len(patches)
    values, vectors = torch.linalg.eigh(scatter)
    floor = values.mean() * 0.30 + 0.002
    return (vectors * (values.clamp_min(0) + floor).pow(-power)) @ vectors.T


class ColorEdges(nn.Module):
    """Spatial distributions of intensities, color differences and edge orientations."""

    def __init__(self, channels):
        super().__init__()
        self.channels = channels
        angles = torch.arange(8) * (torch.pi / 8)
        self.register_buffer("cosine", angles.cos()[None, :, None, None])
        self.register_buffer("sine", angles.sin()[None, :, None, None])
        self.register_buffer("levels", torch.linspace(-0.6, 0.6, 7)[None, None, :, None, None])
        self.dimension = ((channels + (3 if channels == 3 else 0)) * 7 + 8) * 10

    def forward(self, centered):
        gray = centered.mean(1, keepdim=True)
        padded = F.pad(gray, (1,) * 4, mode="replicate")
        horizontal = padded[:, :, 1:-1, 2:] - padded[:, :, 1:-1, :-2]
        vertical = padded[:, :, 2:, 1:-1] - padded[:, :, :-2, 1:-1]
        oriented = (horizontal * self.cosine + vertical * self.sine).abs()
        edge = (oriented - oriented.amax(1, keepdim=True) * 0.72).clamp_min(0) * 12
        color = F.avg_pool2d(centered, 2, ceil_mode=True)
        if self.channels == 3:
            color = torch.cat((color, color - color.roll(1, dims=1)), dim=1)
        histogram = (1 - 5 * (color[:, :, None] - self.levels).abs()).clamp_min(0).flatten(1, 2)
        return torch.cat([F.adaptive_avg_pool2d(signal, (grid,) * 2).flatten(1)
                          for signal in (edge, histogram) for grid in (1, 3)], dim=1)


class FrozenFeatures(nn.Module):
    """Multiscale random convnet with spatially pooled texture and color."""

    def __init__(self, channels, generator, wide=False, nonlinear=0, color_edges=False):
        super().__init__()
        width = 96 if wide else 64
        deep = 256 if wide else 192
        self.structure_grid = 3 if wide else 2
        self.register_buffer("fine", random_filters((width, channels, 5, 5), generator, 0.22))
        self.register_buffer("coarse", random_filters((width, channels, 7 if wide else 5,
                                                       7 if wide else 5), generator, 0.34))
        self.register_buffer("mix", random_filters((deep, 2 * width, 3, 3), generator, 0.50))
        dimension = 2 * width * 9 + deep * self.structure_grid ** 2 + channels * 16
        self.color_edges = ColorEdges(channels) if color_edges else None
        if self.color_edges is not None:
            dimension += self.color_edges.dimension
        self.nonlinear = nonlinear
        if nonlinear:
            self.register_buffer("projection", torch.randn(dimension, nonlinear, generator=generator)
                                 * (3 / dimension ** 0.5))
            self.register_buffer("phase", torch.rand(nonlinear, generator=generator) * 6.283185307)
        self.dimension = dimension + nonlinear

    def condition(self, images, deep=False):
        for filters, view, stride in ((self.fine, images, 3),
                                      (self.coarse, F.avg_pool2d(images, 2, ceil_mode=True), 2)):
            transform = patch_whitener(view, filters.shape[-1], stride)
            filters.copy_(F.normalize(filters.flatten(1) @ transform, dim=1).view_as(filters))
        if deep:
            pooled, _ = self._local(images - 0.5)
            transform = patch_whitener(pooled, 3, 2, center=0, power=0.24)
            self.mix.copy_(F.normalize(self.mix.flatten(1) @ transform, dim=1).view_as(self.mix))

    def _local(self, centered):
        fine = F.conv2d(centered, self.fine, stride=2, padding=2)
        half = F.avg_pool2d(centered, 2, ceil_mode=True)
        coarse = F.conv2d(half, self.coarse, padding=self.coarse.shape[-1] // 2)
        local = torch.cat((fine, coarse), dim=1).abs()
        texture = F.adaptive_avg_pool2d(local, (3, 3)).flatten(1)
        contrast = local.mean((1, 2, 3), keepdim=True).clamp_min(0.035)
        pooled = F.avg_pool2d(local / contrast, 2, ceil_mode=True) - 1.0
        return pooled, texture

    def forward(self, inputs):
        centered = inputs - 0.5
        pooled, texture = self._local(centered)
        deeper = F.conv2d(pooled, self.mix, padding=1).relu()
        structure = F.adaptive_avg_pool2d(deeper, (self.structure_grid,) * 2).flatten(1)
        color = F.adaptive_avg_pool2d(centered, (4, 4)).flatten(1)
        base = torch.cat((texture.float() * 7, structure.float(), color.float() * 2), dim=1)
        if self.color_edges is not None:
            base = torch.cat((base, self.color_edges(centered) * 0.85), dim=1)
        if self.nonlinear:
            expansion = (base @ self.projection + self.phase).cos() * 0.5
            return torch.cat((base, expansion), dim=1)
        return base
