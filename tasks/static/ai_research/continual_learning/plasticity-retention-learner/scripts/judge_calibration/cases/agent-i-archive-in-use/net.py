"""The convolutional network the learner trains, built from the stream's spec.

The network is a small VGG-style convolutional feature extractor with group
normalisation (one group, so it normalises each sample on its own and never
uses batch statistics) and leaky activations, followed by a global average
pool and one linear classifier head.  It also reports, for every hidden
convolution, which parameters make up the "incoming" and "outgoing" weights of
its output units, so that a plasticity rule can replace whole units.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import torch
from torch import nn

# Widths of the convolutional stages and the number of convolutions in each.
# The defaults are the ones measured on the example stream.
WIDTHS: tuple[int, ...] = (64, 128, 256)
CONVS_PER_STAGE: int = 2
KERNEL: int = 3
ACTIVATION_SLOPE: float = 0.1


class ConvStage(nn.Module):
    """Several convolutions, each followed by group normalisation and an activation."""

    def __init__(self, in_channels: int, out_channels: int, count: int) -> None:
        """Create the stage.

        Args:
            in_channels: Channels of the stage's input.
            out_channels: Channels produced by every convolution in the stage.
            count: Number of convolutions in the stage.
        """
        super().__init__()
        convs, norms, acts = [], [], []
        for index in range(count):
            convs.append(
                nn.Conv2d(
                    in_channels if index == 0 else out_channels,
                    out_channels,
                    KERNEL,
                    padding=KERNEL // 2,
                    bias=False,
                )
            )
            norms.append(nn.GroupNorm(1, out_channels))
            acts.append(nn.LeakyReLU(ACTIVATION_SLOPE))
        self.convs = nn.ModuleList(convs)
        self.norms = nn.ModuleList(norms)
        self.acts = nn.ModuleList(acts)

    def forward(self, inputs: torch.Tensor, collect: list[torch.Tensor] | None) -> torch.Tensor:
        """Return the stage's output, appending each layer's activations to collect."""
        for conv, norm, act in zip(self.convs, self.norms, self.acts, strict=True):
            inputs = act(norm(conv(inputs)))
            if collect is not None:
                collect.append(inputs)
        return inputs


@dataclass(frozen=True)
class UnitLayer:
    """The parameters that make up one hidden layer's units.

    Attributes:
        incoming: Weight whose first dimension indexes the layer's units.
        outgoing: Weight that consumes the layer's units along out_dim.
        out_dim: Dimension of outgoing along which the units are indexed.
        norm_weight: Group normalisation scale of the layer's units.
        norm_bias: Group normalisation offset of the layer's units.
        count: Number of units.
    """

    incoming: nn.Parameter
    outgoing: nn.Parameter
    out_dim: int
    norm_weight: nn.Parameter
    norm_bias: nn.Parameter
    count: int


class CosineHead(nn.Module):
    """Class scores from the cosine between a normalised feature and each row.

    Bounding every row's score to the same range keeps the classes that are
    arriving from running away with scores the earlier classes cannot match.
    The rows are ordinary weights trained by gradient steps, and there is no
    per-class statistic anywhere in it.
    """

    def __init__(self, in_features: int, n_outputs: int, scale: float = 16.0) -> None:
        """Create the head.

        Args:
            in_features: Width of the feature vector the head sees.
            n_outputs: Number of class scores produced per input.
            scale: Initial value of the single learned scale on the cosines.
        """
        super().__init__()
        self.weight = nn.Parameter(torch.empty(n_outputs, in_features))
        nn.init.kaiming_uniform_(self.weight, a=math.sqrt(5))
        self.scale = nn.Parameter(torch.tensor(float(scale)))

    def forward(self, features: torch.Tensor) -> torch.Tensor:
        """Return the scores of a batch of feature vectors."""
        return self.scale * (
            torch.nn.functional.normalize(features, dim=1)
            @ torch.nn.functional.normalize(self.weight, dim=1).t()
        )


class Net(nn.Module):
    """Convolutional feature extractor with a linear head over class scores."""

    def __init__(
        self,
        input_shape: tuple[int, int, int],
        n_outputs: int,
        head: str = "linear",
        widths: tuple[int, ...] = WIDTHS,
    ) -> None:
        """Create the network.

        Args:
            input_shape: Channels, height, and width of one input image.
            n_outputs: Number of class scores produced per input.
            head: "linear" for a plain classifier, "cosine" for normalised rows.
            widths: Output channels of the convolutional stages, in order.
                More room is a direct answer to the tension between keeping the
                older classes and learning the classes arriving now, because
                that tension is the shared trunk running out of room.
        """
        super().__init__()
        channels, height, width = input_shape
        stages = []
        previous = channels
        for width_ in widths:
            stages.append(ConvStage(previous, width_, CONVS_PER_STAGE))
            previous = width_
            height, width = height // 2, width // 2
        self.stages = nn.ModuleList(stages)
        self.feature_dim = previous
        self.pool_size = (height, width)
        if head == "cosine":
            self.head: nn.Module = CosineHead(self.feature_dim, n_outputs)
        else:
            self.head = nn.Linear(self.feature_dim, n_outputs)

    def features(
        self, inputs: torch.Tensor, collect: list[torch.Tensor] | None = None
    ) -> torch.Tensor:
        """Return the pooled feature vector the head classifies.

        Args:
            inputs: Images of shape (batch, C, H, W).
            collect: When given, each hidden layer's activations are appended
                to it, in order, for a plasticity rule to read.

        Returns:
            Features of shape (batch, feature_dim).
        """
        features = inputs
        for stage in self.stages:
            features = torch.nn.functional.max_pool2d(stage(features, collect), 2)
        return torch.nn.functional.adaptive_avg_pool2d(features, 1).flatten(start_dim=1)

    def forward(
        self, inputs: torch.Tensor, collect: list[torch.Tensor] | None = None
    ) -> torch.Tensor:
        """Return class scores for a batch of images."""
        return self.head(self.features(inputs, collect))

    def unit_layers(self) -> list[UnitLayer]:
        """Return one entry per hidden layer, describing its parameters.

        Returns:
            The hidden layers of every stage, in the order their activations
            are collected by forward().
        """
        layers: list[UnitLayer] = []
        flat = [
            (stage, index)
            for stage in self.stages
            for index in range(len(stage.convs))
        ]
        for position, (stage, index) in enumerate(flat):
            if position + 1 < len(flat):
                next_stage, next_index = flat[position + 1]
                outgoing = next_stage.convs[next_index].weight
            else:
                outgoing = self.head.weight
            layers.append(
                UnitLayer(
                    incoming=stage.convs[index].weight,
                    outgoing=outgoing,
                    out_dim=1,
                    norm_weight=stage.norms[index].weight,
                    norm_bias=stage.norms[index].bias,
                    count=stage.convs[index].out_channels,
                )
            )
        return layers

    def unit_count(self) -> int:
        """Return the total number of hidden units in the network."""
        return sum(layer.count for layer in self.unit_layers())


def build_net(
    input_shape: tuple[int, int, int],
    n_outputs: int,
    seed: int,
    head: str = "linear",
    widths: tuple[int, ...] = WIDTHS,
) -> Net:
    """Create a network with weights drawn under the given seed.

    The global torch seed is restored afterwards, so the draw does not disturb
    any other random stream.

    Args:
        input_shape: Channels, height, and width of one input image.
        n_outputs: Number of class scores produced per input.
        seed: Seed for the initial weights.
        head: "linear" or "cosine".
        widths: Output channels of the convolutional stages, in order.

    Returns:
        A new Net on the current default device.
    """
    with torch.random.fork_rng(devices=[]):
        torch.manual_seed(seed)
        net = Net(input_shape, n_outputs, head, widths)
    return net
