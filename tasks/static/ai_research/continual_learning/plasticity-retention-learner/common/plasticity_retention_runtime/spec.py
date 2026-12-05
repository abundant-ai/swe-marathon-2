"""The description of a stream that a learner receives when it is created."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

NetworkFamily = Literal["mlp", "cnn"]

# Largest file save() may write, whatever network the learner uses.
STATE_LIMIT_BYTES = 256 * 1024 * 1024


@dataclass(frozen=True)
class StreamSpec:
    """What a learner is told about the stream it is about to learn from.

    Attributes:
        input_shape: Channels, height, and width of one input image.
        n_outputs: Number of classes the learner's predictions range over.
        family: Layout of the starter network that build_network returns:
            "mlp" for a multilayer perceptron, "cnn" for a convolutional net.
            A learner may use any network of its own instead.
        hidden_sizes: Widths of the starter network's fully connected layers.
        conv_channels: Output channels of the starter network's convolutions.
        conv_kernel: Side of the starter network's square convolution kernels.
            Kernels of side 3 are padded to keep the image size; larger ones
            are not padded.
        device: Torch device string the learner and the batches live on.
        state_limit_bytes: Largest allowed size of a file written by save().
        time_limit_seconds: Total wall-clock time allowed for all observe(),
            predict(), save() and load() calls of the stream.
    """

    input_shape: tuple[int, int, int]
    n_outputs: int
    family: NetworkFamily
    hidden_sizes: tuple[int, ...]
    conv_channels: tuple[int, ...]
    device: str
    state_limit_bytes: int
    time_limit_seconds: float
    conv_kernel: int = 3
