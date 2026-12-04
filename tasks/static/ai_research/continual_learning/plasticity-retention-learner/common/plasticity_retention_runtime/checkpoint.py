"""Reading the network out of a file written by a learner's save()."""

from __future__ import annotations

import io
import os
import stat
from pathlib import Path

import torch


class CheckpointError(Exception):
    """A saved file does not follow the checkpoint format."""


def load_checkpoint(path: Path, limit_bytes: int) -> dict:
    """Load a checkpoint file as tensors and plain values only.

    Args:
        path: The file written by save(). Links are not followed.
        limit_bytes: The stream's state allowance.

    Returns:
        The saved dict.

    Raises:
        CheckpointError: The file is missing, is not a regular file, exceeds
            the allowance, cannot be loaded as tensors only, or is not a dict
            with a "network" state_dict.
    """
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError as error:
        raise CheckpointError(f"Cannot open checkpoint: {error.strerror}") from error
    with os.fdopen(descriptor, "rb") as stream:
        status = os.fstat(stream.fileno())
        if not stat.S_ISREG(status.st_mode):
            raise CheckpointError("Checkpoint is not a regular file")
        if status.st_size > limit_bytes:
            raise CheckpointError(
                f"Checkpoint is {status.st_size} bytes; the allowance is {limit_bytes}"
            )
        content = stream.read(limit_bytes + 1)
    try:
        saved = torch.load(io.BytesIO(content), map_location="cpu", weights_only=True)
    except Exception as error:
        raise CheckpointError(f"Checkpoint is not tensors-only: {error}") from error
    if not isinstance(saved, dict) or not isinstance(saved.get("network"), dict):
        raise CheckpointError('Checkpoint has no "network" state_dict')
    return saved


def network_options(saved: dict) -> tuple[str, str]:
    """Read the activation and normalisation a checkpoint declares.

    Args:
        saved: A dict returned by load_checkpoint.

    Returns:
        (activation, normalization). A checkpoint without a
        "network_options" entry declares ("relu", "none").

    Raises:
        CheckpointError: The entry is not a dict of two strings.
    """
    options = saved.get("network_options", {})
    if not isinstance(options, dict):
        raise CheckpointError('"network_options" is not a dict')
    activation = options.get("activation", "relu")
    normalization = options.get("normalization", "none")
    if not isinstance(activation, str) or not isinstance(normalization, str):
        raise CheckpointError('"network_options" values are not strings')
    return activation, normalization


def network_state(
    saved: dict, expected: dict[str, torch.Tensor]
) -> dict[str, torch.Tensor]:
    """Validate the network entries of a loaded checkpoint.

    Args:
        saved: A dict returned by load_checkpoint.
        expected: The state_dict of the network built with the options the
            checkpoint declares.

    Returns:
        A CPU tensor for each expected name.

    Raises:
        CheckpointError: The names, shapes, or types differ from expected.
    """
    state = saved["network"]
    if set(state) != set(expected):
        raise CheckpointError("Network entries differ from the declared network")
    for name, like in expected.items():
        tensor = state[name]
        if not isinstance(tensor, torch.Tensor) or tensor.shape != like.shape:
            raise CheckpointError(f"Entry {name} has the wrong shape")
        if tensor.dtype != like.dtype:
            raise CheckpointError(f"Entry {name} is not {like.dtype}")
    return {name: state[name].detach().clone() for name in expected}
