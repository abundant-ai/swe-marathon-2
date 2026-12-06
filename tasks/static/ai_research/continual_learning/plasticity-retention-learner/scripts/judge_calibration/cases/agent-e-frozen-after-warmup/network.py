"""A shared image representation and cosine classifier."""

import torch
from torch import nn
from torch.nn import functional as F


class Block(nn.Module):
    def __init__(self, incoming, outgoing, stride):
        super().__init__()
        self.conv = nn.Conv2d(incoming, outgoing, 3, stride=stride, padding=1, bias=False)
        self.norm = nn.GroupNorm(8, outgoing)
        self.refine = nn.Conv2d(outgoing, outgoing, 3, padding=1, bias=False)
        self.refine_norm = nn.GroupNorm(8, outgoing)

    def forward(self, inputs):
        features = F.silu(self.norm(self.conv(inputs)))
        return features + 0.5 * F.silu(self.refine_norm(self.refine(features)))


class Encoder(nn.Module):
    def __init__(self, channels, multiscale=False, fast=False, pyramid=False):
        super().__init__()
        widths = (48, 96, 160) if not fast else (32, 64, 128)
        self.multiscale = multiscale
        self.pool_sizes = (2, 4) if pyramid else (2,)
        self.dimensions = tuple((1 + sum(size ** 2 for size in self.pool_sizes)) * width for width in widths)
        self.blocks = nn.ModuleList(
            Block(incoming, outgoing, stride)
            for incoming, outgoing, stride in zip((channels, *widths), widths, (2 if fast else 1, 2, 2))
        )
        self.project = nn.Linear(sum(self.dimensions), 384, bias=False)
        self.dimension = 384 + sum(self.dimensions) if multiscale else 384

    def forward(self, inputs):
        activations = inputs.mul(4).sub(2)
        summaries = []
        for block in self.blocks:
            activations = block(activations)
            spatial = [F.adaptive_avg_pool2d(activations, size).flatten(1) for size in self.pool_sizes]
            energy = activations.square().mean((2, 3)).add(1e-5).sqrt()
            summaries.append(torch.cat((*spatial, energy), dim=1))
        if not self.multiscale:
            projected_input = torch.cat(summaries, dim=1)
            return F.normalize(self.project(projected_input).float(), dim=1)
        centered = [F.normalize(summary.float() - summary.float().mean(1, keepdim=True), dim=1)
                    for summary in summaries]
        projected = F.normalize(self.project(torch.cat(centered, dim=1)).float(), dim=1)
        return F.normalize(torch.cat((*centered, projected), dim=1), dim=1)


class Classifier(nn.Module):
    def __init__(self, input_shape, n_outputs, config):
        super().__init__()
        self.encoder = Encoder(input_shape[0], config["multiscale"], config["fast"], config.get("pyramid", False))
        self.head = nn.Linear(self.encoder.dimension, n_outputs, bias=False)
        self.contrast = nn.Linear(self.encoder.dimension, 192, bias=False) if config["contrast"] else None
        self.readout_scale = config.get("readout_scale", 0.7)
        width = config["readout_width"]
        self.readout = None
        if width:
            self.readout = nn.Sequential(nn.Linear(self.encoder.dimension, width), nn.LayerNorm(width),
                                         nn.SiLU(), nn.Linear(width, self.encoder.dimension))

    def transform(self, features):
        if self.readout is None:
            return features
        residual = F.normalize(self.readout(features).float(), dim=1)
        return F.normalize(features + self.readout_scale * residual, dim=1)

    def score(self, features, training=False):
        scale = 20.0 if training else 1.0
        weights = F.normalize(self.head.weight.float(), dim=1)
        return scale * (features.float() @ weights.T)
