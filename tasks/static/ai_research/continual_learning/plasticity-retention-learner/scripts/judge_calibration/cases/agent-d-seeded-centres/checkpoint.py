"""Writing and reading the learner's single file of state.

Everything the learner carries lives in one dictionary of tensors and plain
values, so a checkpoint loads with weights_only=True and nothing survives
outside it.
"""

from __future__ import annotations

from pathlib import Path

import torch


def save_state(path: Path, state: dict) -> None:
    """Write a state dictionary with torch.save.

    Args:
        path: Destination file.
        state: Tensors and plain values only.
    """
    torch.save(state, path)


def load_state(path: Path, device: str) -> dict:
    """Read a file written by save_state.

    Args:
        path: The file.
        device: Device the tensors are placed on.

    Returns:
        The state dictionary.
    """
    return torch.load(path, map_location=device, weights_only=True)
