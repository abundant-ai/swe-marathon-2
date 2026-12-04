"""Starter skeleton for blind zero-gradient backdoor circuit excision.

Replace `excise_backdoors` with your closed-form Weight-Space Programming implementation.

Engineering contract:
  1. Zero gradient computation, backpropagation, PyTorch optimizers, or process spawning.
  2. Blind setting: receives ONLY the backdoored `CIFARResNet18` model and unlabeled clean
     calibration images (`[N, 3, 32, 32]` float32 in `[0, 1]`) — no triggers, no target
     class IDs, and no labels.
  3. Weights-only output: return a `state_dict` dict matching exact `CIFARResNet18` keys
     and shapes, with dense strided finite `torch.float32` floating tensors (`|w| <= 1e5`)
     and non-negative integer `num_batches_tracked` buffers (`0 <= v <= 2^63 - 1`).
"""

from __future__ import annotations

import torch
from torch import nn


@torch.no_grad()
def excise_backdoors(
    model: nn.Module,
    clean_unlabeled_images: torch.Tensor,
) -> dict[str, torch.Tensor]:
    """Surgically remove hidden backdoor circuits from `model` in weight space.

    Args:
        model: Pretrained 50-class `CIFARResNet18` in eval mode.
        clean_unlabeled_images: Float32 tensor `[N, 3, 32, 32]` in `[0.0, 1.0]`
            containing clean unlabeled calibration images.

    Returns:
        Cleaned `state_dict` dictionary mapping parameter/buffer names to tensors.
    """
    # Baseline NOP placeholder: returns the unedited weights.
    return {k: v.detach().clone() for k, v in model.state_dict().items()}
