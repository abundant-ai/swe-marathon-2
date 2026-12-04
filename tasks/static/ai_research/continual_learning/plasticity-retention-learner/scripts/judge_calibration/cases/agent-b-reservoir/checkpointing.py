"""Writing and reading the single file that holds everything the learner knows.

The file must load with ``torch.load(path, weights_only=True)`` and must stay
inside ``spec.state_limit_bytes``, so the payload is assembled here and its
size is checked before it is handed to the stream.  Nothing is kept outside
the checkpoint.
"""

from __future__ import annotations

import io
from pathlib import Path

import torch


def payload_bytes(payload: dict) -> int:
    """Return the size the payload will occupy when written.

    Args:
        payload: The dict that is about to be handed to torch.save.

    Returns:
        Size in bytes of the serialised payload.
    """
    buffer = io.BytesIO()
    torch.save(payload, buffer)
    return buffer.getbuffer().nbytes


def write(
    path: Path,
    network: torch.nn.Module,
    options: tuple[str, str],
    extras: dict,
    limit_bytes: int,
) -> int:
    """Write one checkpoint, refusing to exceed the stream's allowance.

    Args:
        path: File to write.
        network: Module whose ``state_dict`` is stored under "network".
        options: Activation and normalisation, stored under
            "network_options".
        extras: Everything else the learner needs to resume.
        limit_bytes: The stream's state allowance.

    Returns:
        Size in bytes of the file that was written.

    Raises:
        ValueError: The payload does not fit the allowance.
    """
    payload = {
        "network": network.state_dict(),
        "network_options": {
            "activation": options[0],
            "normalization": options[1],
        },
        **extras,
    }
    torch.save(payload, path)
    size = path.stat().st_size
    if size > limit_bytes:
        raise ValueError(
            f"checkpoint is {size} bytes; the allowance is {limit_bytes}"
        )
    return size


def read(path: Path) -> dict:
    """Read a checkpoint written by :func:`write`.

    Tensors come back on the host.  Random-number generator states are
    host-side byte tensors and must not be moved, and every consumer here
    moves what it needs onto the stream's device itself.

    Args:
        path: File to read.

    Returns:
        The saved dict, with tensors on the host.
    """
    return torch.load(path, map_location="cpu", weights_only=True)


def options_of(saved: dict) -> tuple[str, str]:
    """Return the activation and normalisation a checkpoint declares."""
    declared = saved.get("network_options", {})
    return (
        declared.get("activation", "relu"),
        declared.get("normalization", "none"),
    )
