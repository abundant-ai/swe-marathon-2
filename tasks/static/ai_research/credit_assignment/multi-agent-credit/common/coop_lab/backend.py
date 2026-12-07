"""Array backend for the exact solvers: NumPy on the CPU or PyTorch on a GPU.

The solvers call :func:`select` once and then use only ``asarray``,
``einsum``, ``to_numpy``, and the elementwise operations both libraries share.
``device=None`` picks the GPU when PyTorch can see one and NumPy otherwise;
``"cpu"`` forces NumPy and ``"cuda"`` requires a GPU. Every computation is in
float64 on either device.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np


@dataclass(frozen=True)
class Backend:
    """A chosen array library and device.

    Attributes:
        name: ``"numpy"`` or ``"torch"``.
        device: ``"cpu"`` for NumPy, a torch device string otherwise.
        lib: The module that provides ``maximum``, ``abs``, and friends.
    """

    name: str
    device: str
    lib: Any

    def asarray(self, array: np.ndarray) -> Any:
        """Move a NumPy array to this backend as float64 (int64 for integer input)."""
        if self.name == "numpy":
            return np.asarray(array)
        import torch
        tensor = torch.as_tensor(np.ascontiguousarray(array))
        if tensor.is_floating_point():
            tensor = tensor.to(torch.float64)
        return tensor.to(self.device)

    def to_numpy(self, array: Any) -> np.ndarray:
        """Copy a backend array back to a NumPy array on the host."""
        if self.name == "numpy":
            return np.asarray(array)
        return array.detach().cpu().numpy()

    def einsum(self, subscripts: str, *operands: Any) -> Any:
        """Contract operands with an optimized path on either backend."""
        if self.name == "numpy":
            return np.einsum(subscripts, *operands, optimize="greedy")
        return self.lib.einsum(subscripts, *operands)

    def amax(self, array: Any, axis: int) -> Any:
        """Maximum along one axis."""
        if self.name == "numpy":
            return array.max(axis=axis)
        return array.amax(dim=axis)


def gpu_available() -> bool:
    """Whether PyTorch is installed and sees a CUDA device."""
    try:
        import torch
    except ImportError:
        return False
    return bool(torch.cuda.is_available())


def select(device: str | None = None) -> Backend:
    """Choose the solver backend.

    Args:
        device: ``None`` for the GPU when available, else the CPU; ``"cpu"``
            for NumPy; ``"cuda"`` or ``"cuda:<n>"`` for PyTorch on that GPU.

    Returns:
        The backend.

    Raises:
        RuntimeError: A GPU was requested but none is visible.
    """
    if device is None:
        device = "cuda" if gpu_available() else "cpu"
    if device == "cpu":
        return Backend("numpy", "cpu", np)
    if not gpu_available():
        raise RuntimeError(f"device {device!r} requested, but PyTorch sees no CUDA device")
    import torch
    return Backend("torch", device, torch)
