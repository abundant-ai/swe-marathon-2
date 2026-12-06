"""Convolutional features and operations on their weights."""

import torch
from torch import nn
from torch.nn import functional as F


class Stage(nn.Module):
    def __init__(self, incoming, width):
        super().__init__()
        self.expand = nn.Conv2d(incoming, width, 3, padding=1, bias=False)
        self.norm = nn.BatchNorm2d(width)
        self.refine = nn.Conv2d(width, width, 3, padding=1, bias=False)
        self.refine_norm = nn.BatchNorm2d(width)

    def forward(self, inputs):
        coarse = F.gelu(self.norm(F.max_pool2d(self.expand(inputs), 2)))
        return F.gelu(coarse + self.refine_norm(self.refine(coarse)))


class Encoder(nn.Module):
    widths = (64, 128, 256)
    spatial = False

    def __init__(self, channels, classes):
        super().__init__()
        self.stem = nn.Sequential(
            nn.Conv2d(channels, 32, 3, padding=1, bias=False),
            nn.BatchNorm2d(32), nn.GELU(),
        )
        self.stages = nn.ModuleList(
            Stage(incoming, outgoing)
            for incoming, outgoing in zip((32, *self.widths), self.widths)
        )
        self.head = nn.Linear(self.widths[-1], classes, bias=False)
        self.feature_size = 2 * sum(self.widths)
        if self.spatial:
            self.feature_size += self.widths[1] + 2 * self.widths[2]

    def forward(self, inputs, embedding=False, projection=False):
        features = self.stem((inputs - 0.5) * 4)
        pooled, spatial = [], []
        for index, stage in enumerate(self.stages):
            features = stage(features)
            if embedding:
                average = features.mean(dim=(2, 3))
                pooled.extend((average, features.amax(dim=(2, 3))))
                if self.spatial and index > 0:
                    midpoint = features.shape[2] // 2
                    if midpoint:
                        north = features[:, :, :midpoint].mean(dim=(2, 3))
                        south = features[:, :, midpoint:].mean(dim=(2, 3))
                        spatial.append(north - south)
                    else:
                        spatial.append(torch.zeros_like(average))
                if self.spatial and index == len(self.stages) - 1:
                    if min(features.shape[-2:]) > 2:
                        center = features[:, :, 1:-1, 1:-1].mean(dim=(2, 3))
                        spatial.append(center - average)
                    else:
                        spatial.append(torch.zeros_like(average))
        if embedding:
            return torch.cat(pooled + spatial, dim=1).float()
        global_average = features.mean(dim=(2, 3))
        logits = self.head(global_average)
        return (logits, self.projection(global_average)) if projection else logits


class ContrastiveEncoder(Encoder):
    def __init__(self, channels, classes):
        super().__init__(channels, classes)
        width = self.widths[-1]
        self.projection = nn.Sequential(
            nn.Linear(width, width, bias=False), nn.BatchNorm1d(width), nn.GELU(),
            nn.Linear(width, 128, bias=False),
        )


class SpatialEncoder(Encoder):
    spatial = True


class SpatialContrastiveEncoder(ContrastiveEncoder):
    spatial = True


def flip_features(encoder, images):
    """Average a fixed pair of views independently for every image."""
    combined = torch.cat((images, images.flip((3,)))).contiguous(memory_format=torch.channels_last)
    original, mirrored = encoder(combined, embedding=True).chunk(2)
    return (original + mirrored) * 0.5


@torch.no_grad()
def average_weights(target, source, fraction):
    """Include BN population moments, but not the integer BN counters."""
    target_values = list(target.parameters()) + list(target.buffers())
    source_values = list(source.parameters()) + list(source.buffers())
    pairs = [(dst, src) for dst, src in zip(target_values, source_values)
             if dst.is_floating_point()]
    torch._foreach_lerp_([dst for dst, _ in pairs], [src for _, src in pairs], fraction)
