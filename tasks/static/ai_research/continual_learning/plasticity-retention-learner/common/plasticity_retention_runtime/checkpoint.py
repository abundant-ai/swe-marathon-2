"""Reading a file written by a learner's save() as tensors and plain values."""

from __future__ import annotations

import io
import os
import stat
from pathlib import Path

import torch


class CheckpointError(Exception):
    """A saved file does not follow the checkpoint format."""


def load_checkpoint(path: Path, limit_bytes: int) -> object:
    """Load a checkpoint file as tensors and plain values only.

    Args:
        path: The file written by save(). Links are not followed.
        limit_bytes: The stream's state allowance.

    Returns:
        The saved object.

    Raises:
        CheckpointError: The file is missing, is not a regular file, exceeds
            the allowance, or cannot be loaded as tensors and plain values.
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
        return torch.load(io.BytesIO(content), map_location="cpu", weights_only=True)
    except Exception as error:
        raise CheckpointError(f"Checkpoint is not tensors-only: {error}") from error
