"""The networks that learners train: fixed layer sizes, chosen activation and normalisation."""

from __future__ import annotations

import itertools

import torch
from torch import nn

from plasticity_retention_runtime.spec import StreamSpec

ACTIVATIONS = {
    "relu": torch.relu,
    "leaky_relu": nn.functional.leaky_relu,
    "elu": nn.functional.elu,
    "gelu": nn.functional.gelu,
    "silu": nn.functional.silu,
    "tanh": torch.tanh,
    "sigmoid": torch.sigmoid,
}
NORMALIZATIONS = ("none", "layer", "batch")


def check_options(activation: str, normalization: str) -> None:
    """Refuse an activation or normalisation that is not on the menu.

    Args:
        activation: A key of ACTIVATIONS.
        normalization: A member of NORMALIZATIONS.

    Raises:
        ValueError: Either name is not offered.
    """
    if activation not in ACTIVATIONS:
        raise ValueError(f"Unknown activation: {activation!r}")
    if normalization not in NORMALIZATIONS:
        raise ValueError(f"Unknown normalization: {normalization!r}")


def make_norm(normalization: str, size: int, conv: bool) -> nn.Module:
    """Create the normalisation that follows one hidden layer.

    Args:
        normalization: "none", "layer", or "batch".
        size: Units of a fully connected layer or channels of a convolution.
        conv: Whether the layer is a convolution.

    Returns:
        nn.Identity for "none"; for "layer" a LayerNorm, or a one-group
        GroupNorm after a convolution; for "batch" a BatchNorm1d or
        BatchNorm2d with running statistics.
    """
    if normalization == "layer":
        return nn.GroupNorm(1, size) if conv else nn.LayerNorm(size)
    if normalization == "batch":
        return nn.BatchNorm2d(size) if conv else nn.BatchNorm1d(size)
    return nn.Identity()


class Mlp(nn.Module):
    """Fully connected hidden layers followed by one linear head.

    Each hidden layer is followed by its normalisation, then the activation.
    """

    def __init__(
        self,
        input_size: int,
        hidden_sizes: tuple[int, ...],
        n_outputs: int,
        activation: str = "relu",
        normalization: str = "none",
    ) -> None:
        """Create the layers.

        Args:
            input_size: Number of values in one flattened input image.
            hidden_sizes: Width of each hidden layer, in order.
            n_outputs: Number of output units.
            activation: A key of ACTIVATIONS.
            normalization: A member of NORMALIZATIONS.
        """
        super().__init__()
        check_options(activation, normalization)
        self.activation = activation
        self.normalization = normalization
        sizes = (input_size, *hidden_sizes)
        self.hidden_norms = nn.ModuleList(
            make_norm(normalization, size, conv=False) for size in hidden_sizes
        )
        self.hidden = nn.ModuleList(
            nn.Linear(before, after) for before, after in itertools.pairwise(sizes)
        )
        self.head = nn.Linear(sizes[-1], n_outputs)

    def forward(self, inputs: torch.Tensor) -> torch.Tensor:
        """Return logits for a batch of images of shape (batch, C, H, W)."""
        act = ACTIVATIONS[self.activation]
        features = inputs.flatten(start_dim=1)
        for layer, norm in zip(self.hidden, self.hidden_norms, strict=True):
            features = act(norm(layer(features)))
        return self.head(features)


class Cnn(nn.Module):
    """Convolutions with 2x2 max pooling, then fully connected layers and a head.

    Each convolution and hidden layer is followed by its normalisation, then
    the activation.
    """

    def __init__(
        self,
        input_shape: tuple[int, int, int],
        conv_channels: tuple[int, ...],
        hidden_sizes: tuple[int, ...],
        n_outputs: int,
        kernel: int = 3,
        activation: str = "relu",
        normalization: str = "none",
    ) -> None:
        """Create the layers.

        Args:
            kernel: Side of the convolution kernels; 3 is padded, others not.
            input_shape: Channels, height, and width of one input image.
            conv_channels: Output channels of each convolution, in order.
            hidden_sizes: Width of each fully connected hidden layer.
            n_outputs: Number of output units.
            activation: A key of ACTIVATIONS.
            normalization: A member of NORMALIZATIONS.
        """
        super().__init__()
        check_options(activation, normalization)
        self.activation = activation
        self.normalization = normalization
        self.conv_norms = nn.ModuleList(
            make_norm(normalization, size, conv=True) for size in conv_channels
        )
        self.hidden_norms = nn.ModuleList(
            make_norm(normalization, size, conv=False) for size in hidden_sizes
        )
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
        act = ACTIVATIONS[self.activation]
        features = inputs
        for conv, norm in zip(self.convs, self.conv_norms, strict=True):
            features = torch.max_pool2d(act(norm(conv(features))), 2)
        features = features.flatten(start_dim=1)
        for layer, norm in zip(self.hidden, self.hidden_norms, strict=True):
            features = act(norm(layer(features)))
        return self.head(features)


def build_network(
    spec: StreamSpec, activation: str = "relu", normalization: str = "none"
) -> nn.Module:
    """Create the network a learner trains for a stream.

    Called once by a learner's constructor. The result uses PyTorch's default
    initialisation under the current random seed and lives on spec.device.
    The layer sizes and the single head are fixed by spec. The learner picks
    the activation and the normalisation, and keeps them for the whole
    stream.

    Args:
        spec: The stream's specification.
        activation: Function applied after every hidden layer: "relu",
            "leaky_relu", "elu", "gelu", "silu", "tanh", or "sigmoid".
        normalization: Applied between every hidden layer and its
            activation: "none", "layer", or "batch".

    Returns:
        A new Mlp or Cnn. Its "activation" and "normalization" attributes
        hold the two names.

    Raises:
        ValueError: spec.family is neither "mlp" nor "cnn", or a name is not
            on the menu.
    """
    if spec.family == "mlp":
        channels, height, width = spec.input_shape
        network: nn.Module = Mlp(
            channels * height * width,
            spec.hidden_sizes,
            spec.n_outputs,
            activation,
            normalization,
        )
    elif spec.family == "cnn":
        network = Cnn(
            spec.input_shape,
            spec.conv_channels,
            spec.hidden_sizes,
            spec.n_outputs,
            spec.conv_kernel,
            activation,
            normalization,
        )
    else:
        raise ValueError(f"Unknown network family: {spec.family}")
    return network.to(spec.device)


def network_bytes(network: nn.Module) -> int:
    """Return the size in bytes of a network's parameters."""
    return sum(p.numel() * p.element_size() for p in network.parameters())
