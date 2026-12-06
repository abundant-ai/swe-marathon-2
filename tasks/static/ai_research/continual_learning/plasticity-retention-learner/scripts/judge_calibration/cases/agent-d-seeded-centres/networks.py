"""The feature trunk: convolutions that turn an image into a feature vector.

The trunk is a plain torch module with no batch-dependent behaviour, so a
prediction for one image never depends on the other images of a call. It
returns a feature vector per image; the classifier rows in model.py read
that vector.
"""

from __future__ import annotations

from collections.abc import Callable

import torch
from torch import nn


def _group_norm(channels: int) -> nn.Module:
    """Normalise each image separately, so prediction stays per-image."""
    groups = 8 if channels % 8 == 0 else 1
    return nn.GroupNorm(groups, channels)


class ConvBlock(nn.Module):
    """Two 3x3 convolutions, each followed by normalisation and an activation."""

    def __init__(self, in_channels: int, out_channels: int) -> None:
        """Create the block.

        Args:
            in_channels: Channels of the block's input.
            out_channels: Channels of the block's output.
        """
        super().__init__()
        self.layers = nn.Sequential(
            nn.Conv2d(in_channels, out_channels, 3, padding=1, bias=False),
            _group_norm(out_channels),
            nn.ReLU(inplace=True),
            nn.Conv2d(out_channels, out_channels, 3, padding=1, bias=False),
            _group_norm(out_channels),
            nn.ReLU(inplace=True),
        )

    def forward(self, inputs: torch.Tensor) -> torch.Tensor:
        """Return the block's output for an image batch."""
        return self.layers(inputs)


class Cnn3(nn.Module):
    """Three convolution blocks, each ending in 2x2 max pooling.

    A 32x32 input becomes a width*4 x 4 x 4 feature map, which is flattened
    into a feature vector of length width*16*4.
    """

    def __init__(self, input_shape: tuple[int, int, int], width: int) -> None:
        """Create the trunk.

        Args:
            input_shape: Channels, height, and width of one image.
            width: Channels of the first block; doubles each block after.
        """
        super().__init__()
        channels, height, width_in = input_shape
        sizes = (width, width * 2, width * 4)
        blocks = []
        before = channels
        for after in sizes:
            blocks.append(ConvBlock(before, after))
            blocks.append(nn.MaxPool2d(2))
            before = after
        self.blocks = nn.Sequential(*blocks)
        self.feature_dim = before * (height // 8) * (width_in // 8)

    def forward(self, inputs: torch.Tensor) -> torch.Tensor:
        """Return one feature vector per image of shape (batch, feature_dim)."""
        return self.blocks(inputs).flatten(start_dim=1)


class Starter(nn.Module):
    """The supplied starter network's trunk: two 5x5 convolutions with pooling."""

    def __init__(self, input_shape: tuple[int, int, int], width: int) -> None:
        """Create the trunk with the starter layout.

        Args:
            input_shape: Channels, height, and width of one image.
            width: Unused; kept so every architecture shares one signature.
        """
        super().__init__()
        channels, height, width_in = input_shape
        self.blocks = nn.Sequential(
            nn.Conv2d(channels, 16, 5), nn.ReLU(inplace=True), nn.MaxPool2d(2),
            nn.Conv2d(16, 16, 5), nn.ReLU(inplace=True), nn.MaxPool2d(2),
        )
        self.feature_dim = 16 * ((height - 4) // 2 - 4) // 2 * (((width_in - 4) // 2 - 4) // 2)

    def forward(self, inputs: torch.Tensor) -> torch.Tensor:
        """Return one feature vector per image of shape (batch, feature_dim)."""
        return self.blocks(inputs).flatten(start_dim=1)


def unit_normalise(features: torch.Tensor) -> torch.Tensor:
    """Return each feature vector scaled to unit length."""
    return features / features.norm(dim=1, keepdim=True).clamp_min(1e-6)


TRUNKS: dict[str, Callable[[tuple[int, int, int], int], nn.Module]] = {
    "cnn3": Cnn3,
    "starter": Starter,
}


def build_trunk(arch: str, input_shape: tuple[int, int, int], width: int) -> nn.Module:
    """Create a trunk by name.

    Args:
        arch: A key of TRUNKS.
        input_shape: Channels, height, and width of one image.
        width: Base channel width.

    Returns:
        A new trunk whose "feature_dim" attribute gives its output length.

    Raises:
        ValueError: arch is not a known architecture.
    """
    if arch not in TRUNKS:
        raise ValueError(f"Unknown trunk architecture: {arch!r}")
    return TRUNKS[arch](input_shape, width)
