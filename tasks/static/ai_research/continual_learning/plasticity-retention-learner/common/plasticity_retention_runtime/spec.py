"""The description of a stream that a learner receives when it is created."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

NetworkFamily = Literal["mlp", "cnn"]

# Allowance for learner state beyond the network itself.
STATE_NETWORK_MULTIPLE = 4
STATE_STORED_EXAMPLES = 200
STATE_OVERHEAD_BYTES = 1 << 16


@dataclass(frozen=True)
class StreamSpec:
    """What a learner is told about the stream it is about to learn from.

    Attributes:
        input_shape: Channels, height, and width of one input image.
        n_outputs: Number of output units of the network's single head.
        family: "mlp" for a multilayer perceptron, "cnn" for a convolutional net.
        hidden_sizes: Widths of the fully connected ReLU layers before the head.
        conv_channels: Output channels of each convolution; empty for "mlp".
        conv_kernel: Side of the square convolution kernels. Kernels of side 3
            are padded to keep the image size; larger ones are not padded.
        device: Torch device string the network and the batches live on.
        state_limit_bytes: Largest allowed size of a file written by save().
        time_limit_seconds: Total wall-clock time allowed for all observe() calls.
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


def state_limit_bytes(
    network_size_bytes: int, input_shape: tuple[int, int, int]
) -> int:
    """Compute the checkpoint allowance for a network and input size.

    Used by spec_for when a stream's specification is built. The allowance
    covers the network, optimizer statistics of a few times its size, and a
    small sample of stored examples.

    Args:
        network_size_bytes: Size of the network's parameters as float32.
        input_shape: Channels, height, and width of one input image.

    Returns:
        The allowance in bytes: four times the network, plus 200 examples
        stored as float32 inputs with int64 labels, plus 64 KiB of file overhead.
    """
    channels, height, width = input_shape
    example_bytes = channels * height * width * 4 + 8
    return (
        STATE_NETWORK_MULTIPLE * network_size_bytes
        + STATE_STORED_EXAMPLES * example_bytes
        + STATE_OVERHEAD_BYTES
    )
