"""Shared torch setup for the model adapters.

Answers have to be reproducible run to run, so every adapter goes through here: greedy
decoding elsewhere, and here deterministic kernels, no TF32 and a fixed seed.
"""

from __future__ import annotations

import os


def torch_runtime(device: str):
    os.environ.setdefault("CUBLAS_WORKSPACE_CONFIG", ":4096:8")
    import torch

    torch.use_deterministic_algorithms(True, warn_only=True)
    torch.backends.cuda.matmul.allow_tf32 = False
    torch.backends.cudnn.allow_tf32 = False
    torch.manual_seed(0)
    if device.startswith("cuda") and not torch.cuda.is_available():
        raise RuntimeError(f"device {device!r} is configured but CUDA is not available")
    return torch
