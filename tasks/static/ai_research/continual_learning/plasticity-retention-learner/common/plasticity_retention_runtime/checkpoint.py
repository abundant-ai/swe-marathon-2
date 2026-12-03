"""Reading the network out of a file written by a learner's save()."""

from __future__ import annotations

import io
import os
import stat
from pathlib import Path

import torch


class CheckpointError(Exception):
    """A saved file does not follow the checkpoint format."""


def read_network_state(
    path: Path, expected: dict[str, torch.Size], limit_bytes: int
) -> dict[str, torch.Tensor]:
    """Read and validate the network parameters stored in a checkpoint.

    Used by run_stream whenever the network is read. The file must be a
    torch.save() of a dict whose "network" entry is the network's state_dict.
    Only tensors are loaded; other Python objects in the file are refused.

    Args:
        path: The file written by save(). Links are not followed.
        expected: Parameter names and shapes of build_network(spec).
        limit_bytes: The stream's state allowance.

    Returns:
        A float32 CPU tensor for each expected parameter name.

    Raises:
        CheckpointError: The file is missing, is not a regular file, exceeds
            the allowance, cannot be loaded as tensors only, lacks "network",
            or its parameter names, shapes, or types differ from expected.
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
    state = saved.get("network") if isinstance(saved, dict) else None
    if not isinstance(state, dict):
        raise CheckpointError('Checkpoint has no "network" state_dict')
    if set(state) != set(expected):
        raise CheckpointError("Network parameter names differ from build_network(spec)")
    for name, shape in expected.items():
        tensor = state[name]
        if not isinstance(tensor, torch.Tensor) or tensor.shape != shape:
            raise CheckpointError(f"Parameter {name} has the wrong shape")
        if tensor.dtype != torch.float32:
            raise CheckpointError(f"Parameter {name} is not float32")
    return {name: state[name].detach().clone() for name in expected}
