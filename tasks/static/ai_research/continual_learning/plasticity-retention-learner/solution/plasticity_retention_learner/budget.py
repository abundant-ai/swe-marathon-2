"""Splits the checkpoint allowance between the optimizer and stored examples."""

from __future__ import annotations

from plasticity_retention_runtime import StreamSpec, build_network, network_bytes

# The file holds the network and Adam's two moment estimates.
NETWORK_COPIES = 3
FILE_MARGIN_BYTES = 48_000


def store_capacity(spec: StreamSpec, largest: int = 2000) -> int:
    """Return how many uint8 examples fit beside the network and optimizer.

    Args:
        spec: The stream's specification.
        largest: Upper bound on the answer.

    Returns:
        The number of examples, at least 0.
    """
    channels, height, width = spec.input_shape
    example_bytes = channels * height * width + 8
    free = (
        spec.state_limit_bytes
        - NETWORK_COPIES * network_bytes(build_network(spec))
        - FILE_MARGIN_BYTES
    )
    return max(0, min(largest, free // example_bytes))
