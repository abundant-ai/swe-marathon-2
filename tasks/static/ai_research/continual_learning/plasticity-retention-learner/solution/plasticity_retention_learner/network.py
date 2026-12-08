"""A shared image representation and cosine classifier."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import torch
from torch import nn
from torch.nn import functional


class Block(nn.Module):
    """A strided convolution followed by a damped residual refinement."""

    def __init__(self, incoming: int, outgoing: int, stride: int) -> None:
        """Build the two convolutions and their group normalizations.

        Args:
            incoming: Channels of the input.
            outgoing: Channels of the output.
            stride: Stride of the first convolution.
        """
        super().__init__()
        self.conv = nn.Conv2d(
            incoming, outgoing, 3, stride=stride, padding=1, bias=False
        )
        self.norm = nn.GroupNorm(8, outgoing)
        self.refine = nn.Conv2d(outgoing, outgoing, 3, padding=1, bias=False)
        self.refine_norm = nn.GroupNorm(8, outgoing)

    def forward(self, inputs: torch.Tensor) -> torch.Tensor:
        """Apply the block.

        Args:
            inputs: Activations, shape (batch, incoming, height, width).

        Returns:
            Activations with `outgoing` channels at the reduced resolution.
        """
        features = functional.silu(self.norm(self.conv(inputs)))
        refined = functional.silu(self.refine_norm(self.refine(features)))
        return features + 0.5 * refined


class Encoder(nn.Module):
    """Three blocks whose pooled responses and response energies form the features."""

    def __init__(
        self,
        channels: int,
        multiscale: bool = False,
        fast: bool = False,
        pyramid: bool = False,
        widths: tuple[int, ...] = (),
        strides: tuple[int, ...] = (),
    ) -> None:
        """Build the blocks and the projection of their summaries.

        Args:
            channels: Channels of the input images.
            multiscale: Return the centered summary of every block next to the
                projection, not the projection alone.
            fast: Use narrower blocks and halve the resolution in the first one.
            pyramid: Pool every block to 4x4 as well as to 2x2.
            widths: Channels of each block; empty for the widths `fast` selects.
            strides: Stride of each block; empty for the strides `fast` selects.
        """
        super().__init__()
        widths = tuple(widths) or ((48, 96, 160) if not fast else (32, 64, 128))
        self.multiscale = multiscale
        self.pool_sizes = (2, 4) if pyramid else (2,)
        cells = 1 + sum(size**2 for size in self.pool_sizes)
        self.dimensions = tuple(cells * width for width in widths)
        strides = tuple(strides) or (2 if fast else 1, *(2,) * (len(widths) - 1))
        self.blocks = nn.ModuleList(
            Block(incoming, outgoing, stride)
            for incoming, outgoing, stride in zip((channels, *widths), widths, strides)
        )
        self.project = nn.Linear(sum(self.dimensions), 384, bias=False)
        self.dimension = 384 + sum(self.dimensions) if multiscale else 384

    def forward(self, inputs: torch.Tensor) -> torch.Tensor:
        """Encode images as unit-length feature vectors.

        Args:
            inputs: Images in [0, 1], shape (batch, channels, height, width).

        Returns:
            Feature vectors, shape (batch, dimension).
        """
        activations = inputs.mul(4).sub(2)
        summaries = []
        for block in self.blocks:
            activations = block(activations)
            spatial = [
                functional.adaptive_avg_pool2d(activations, size).flatten(1)
                for size in self.pool_sizes
            ]
            energy = activations.square().mean((2, 3)).add(1e-5).sqrt()
            summaries.append(torch.cat((*spatial, energy), dim=1))
        if not self.multiscale:
            projected_input = torch.cat(summaries, dim=1)
            return functional.normalize(self.project(projected_input).float(), dim=1)
        centered = [
            functional.normalize(
                summary.float() - summary.float().mean(1, keepdim=True), dim=1
            )
            for summary in summaries
        ]
        projected = self.project(torch.cat(centered, dim=1)).float()
        projected = functional.normalize(projected, dim=1)
        return functional.normalize(torch.cat((*centered, projected), dim=1), dim=1)


class Translator(nn.Module):
    """Maps unit feature vectors of an earlier encoder to those of the current one."""

    def __init__(self, dimension: int, width: int) -> None:
        """Build a residual map that starts as the identity.

        Args:
            dimension: Length of a feature vector.
            width: Hidden width.
        """
        super().__init__()
        self.inner = nn.Sequential(
            nn.Linear(dimension, width),
            nn.LayerNorm(width),
            nn.SiLU(),
            nn.Linear(width, dimension),
        )
        self.reset()

    @torch.no_grad()
    def reset(self) -> None:
        """Return to the identity map."""
        self.inner[-1].weight.zero_()
        self.inner[-1].bias.zero_()

    def forward(self, features: torch.Tensor) -> torch.Tensor:
        """Translate unit-length feature vectors.

        Args:
            features: Unit-length vectors of the earlier encoder.

        Returns:
            Unit-length vectors in the space of the current encoder.
        """
        features = features.float()
        return functional.normalize(features + self.inner(features).float(), dim=1)


class Classifier(nn.Module):
    """The encoder, a cosine readout, and the optional contrast and residual layers."""

    def __init__(
        self, input_shape: tuple[int, ...], n_outputs: int, config: Mapping[str, Any]
    ) -> None:
        """Build the modules in a fixed order, which fixes their initial weights.

        Args:
            input_shape: Shape of one image, channels first.
            n_outputs: Number of classes.
            config: Settings. `multiscale`, `fast`, `contrast` and
                `readout_width` are required; `pyramid` and `readout_scale`
                are optional.
        """
        super().__init__()
        self.encoder = Encoder(
            input_shape[0],
            config["multiscale"],
            config["fast"],
            config.get("pyramid", False),
            tuple(config.get("widths", ())),
            tuple(config.get("strides", ())),
        )
        dimension = self.encoder.dimension
        self.head = nn.Linear(dimension, n_outputs, bias=False)
        self.contrast = (
            nn.Linear(dimension, 192, bias=False) if config["contrast"] else None
        )
        self.readout_scale = config.get("readout_scale", 0.7)
        width = config["readout_width"]
        self.readout = None
        if width:
            self.readout = nn.Sequential(
                nn.Linear(dimension, width),
                nn.LayerNorm(width),
                nn.SiLU(),
                nn.Linear(width, dimension),
            )

    def transform(self, features: torch.Tensor) -> torch.Tensor:
        """Add the trainable residual to the features, when there is one.

        Args:
            features: Unit-length feature vectors, shape (batch, dimension).

        Returns:
            The features, unchanged without a residual readout and renormalized
            with one.
        """
        if self.readout is None:
            return features
        residual = functional.normalize(self.readout(features).float(), dim=1)
        return functional.normalize(features + self.readout_scale * residual, dim=1)

    def score(self, features: torch.Tensor, training: bool = False) -> torch.Tensor:
        """Score every class by the cosine between features and readout rows.

        Args:
            features: Unit-length feature vectors, shape (batch, dimension).
            training: Multiply the cosines by 20 for use in a cross-entropy.

        Returns:
            Scores, shape (batch, classes).
        """
        scale = 20.0 if training else 1.0
        weights = functional.normalize(self.head.weight.float(), dim=1)
        return scale * (features.float() @ weights.T)
