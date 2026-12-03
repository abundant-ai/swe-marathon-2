"""The fixed networks that learners train."""

from __future__ import annotations

import itertools

import torch
from torch import nn

from plasticity_retention_runtime.spec import StreamSpec


class Mlp(nn.Module):
    """Fully connected ReLU layers followed by one linear head."""

    def __init__(
        self, input_size: int, hidden_sizes: tuple[int, ...], n_outputs: int
    ) -> None:
        """Create the layers.

        Args:
            input_size: Number of values in one flattened input image.
            hidden_sizes: Width of each hidden layer, in order.
            n_outputs: Number of output units.
        """
        super().__init__()
        sizes = (input_size, *hidden_sizes)
        self.hidden = nn.ModuleList(
            nn.Linear(before, after) for before, after in itertools.pairwise(sizes)
        )
        self.head = nn.Linear(sizes[-1], n_outputs)

    def forward(self, inputs: torch.Tensor) -> torch.Tensor:
        """Return logits for a batch of images of shape (batch, C, H, W)."""
        features = inputs.flatten(start_dim=1)
        for layer in self.hidden:
            features = torch.relu(layer(features))
        return self.head(features)


class Cnn(nn.Module):
    """Convolutions with ReLU and 2x2 max pooling, then ReLU layers and a head."""

    def __init__(
        self,
        input_shape: tuple[int, int, int],
        conv_channels: tuple[int, ...],
        hidden_sizes: tuple[int, ...],
        n_outputs: int,
        kernel: int = 3,
    ) -> None:
        """Create the layers.

        Args:
            kernel: Side of the convolution kernels; 3 is padded, others not.
            input_shape: Channels, height, and width of one input image.
            conv_channels: Output channels of each convolution, in order.
            hidden_sizes: Width of each fully connected hidden layer.
            n_outputs: Number of output units.
        """
        super().__init__()
        channels, height, width = input_shape
        planes = (channels, *conv_channels)
        padding = 1 if kernel == 3 else 0
        shrink = 0 if kernel == 3 else kernel - 1
        self.convs = nn.ModuleList(
            nn.Conv2d(before, after, kernel_size=kernel, padding=padding)
            for before, after in itertools.pairwise(planes)
        )
        for _ in conv_channels:
            height, width = (height - shrink) // 2, (width - shrink) // 2
        sizes = (planes[-1] * height * width, *hidden_sizes)
        self.hidden = nn.ModuleList(
            nn.Linear(before, after) for before, after in itertools.pairwise(sizes)
        )
        self.head = nn.Linear(sizes[-1], n_outputs)

    def forward(self, inputs: torch.Tensor) -> torch.Tensor:
        """Return logits for a batch of images of shape (batch, C, H, W)."""
        features = inputs
        for conv in self.convs:
            features = torch.max_pool2d(torch.relu(conv(features)), 2)
        features = features.flatten(start_dim=1)
        for layer in self.hidden:
            features = torch.relu(layer(features))
        return self.head(features)


def build_network(spec: StreamSpec) -> nn.Module:
    """Create the network a learner must train for a stream.

    Called once by a learner's constructor. The result uses PyTorch's default
    initialisation under the current random seed and lives on spec.device.

    Args:
        spec: The stream's specification.

    Returns:
        A new Mlp or Cnn whose layers and parameter shapes are fixed by spec.

    Raises:
        ValueError: spec.family is neither "mlp" nor "cnn".
    """
    if spec.family == "mlp":
        channels, height, width = spec.input_shape
        network: nn.Module = Mlp(
            channels * height * width, spec.hidden_sizes, spec.n_outputs
        )
    elif spec.family == "cnn":
        network = Cnn(
            spec.input_shape,
            spec.conv_channels,
            spec.hidden_sizes,
            spec.n_outputs,
            spec.conv_kernel,
        )
    else:
        raise ValueError(f"Unknown network family: {spec.family}")
    return network.to(spec.device)


def network_bytes(network: nn.Module) -> int:
    """Return the size in bytes of a network's parameters."""
    return sum(p.numel() * p.element_size() for p in network.parameters())
