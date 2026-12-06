"""Reading and writing the learner's single state file."""

from __future__ import annotations

from pathlib import Path

import torch


def write(path: Path, state: dict) -> None:
    """Write a state dictionary of tensors and plain values.

    Args:
        path: Destination file.
        state: Everything the learner carries.
    """
    torch.save(state, path)


def read(path: Path, device: str) -> dict:
    """Read a state dictionary written by write().

    Args:
        path: A file written by write().
        device: Device the tensors are moved to.

    Returns:
        The state dictionary.
    """
    return torch.load(path, map_location=device, weights_only=True)
