"""Small, batch-independent, multiscale image classifier."""

import torch
from torch import nn
from torch.nn import functional as F


class Block(nn.Sequential):
    def __init__(self, channels_in, channels_out, stride):
        super().__init__(
            nn.Conv2d(channels_in, channels_out, 3, stride, 1, bias=False),
            nn.GroupNorm(8, channels_out),
            nn.SiLU(),
            nn.Conv2d(channels_out, channels_out, 3, 1, 1, bias=False),
            nn.GroupNorm(8, channels_out),
            nn.SiLU(),
        )


class Classifier(nn.Module):
    def __init__(self, channels_in, n_outputs, width):
        super().__init__()
        self.blocks = nn.ModuleList(
            Block(cin, cout, stride)
            for cin, cout, stride in (
                (channels_in, width, 2),
                (width, 2 * width, 2),
                (2 * width, 3 * width, 2),
            )
        )
        self.project = nn.Sequential(
            nn.Linear(4 * (1 + 2 + 3) * width, 256),
            nn.LayerNorm(256),
        )
        self.head = nn.Linear(256, n_outputs, bias=False)

    def forward(self, images):
        pooled = []
        hidden = 2 * images - 1
        for block in self.blocks:
            hidden = block(hidden)
            pooled.append(F.adaptive_avg_pool2d(hidden, (2, 2)).flatten(1))
        features = F.normalize(self.project(torch.cat(pooled, dim=1)).float(), dim=1)
        scores = F.linear(features, F.normalize(self.head.weight.float(), dim=1)).float()
        return scores, features
