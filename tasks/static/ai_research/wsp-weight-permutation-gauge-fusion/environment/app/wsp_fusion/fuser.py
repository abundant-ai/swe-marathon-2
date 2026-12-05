"""Zero-gradient weight-space model fuser (starter baseline).

Replace `align_and_fuse` with your zero-gradient weight-space alignment, repair,
and 4-model 100-class fusion implementation.
"""

from __future__ import annotations

import torch
from torch import nn


@torch.no_grad()
def align_and_fuse(
    models: list[nn.Module],
    model_class_subsets: list[list[int]],
    unlabeled_images: torch.Tensor,
) -> dict[str, torch.Tensor]:
    """Align and fuse 4 specialist CIFARResNet18 models into a single 100-class state_dict.

    Args:
        models: List of 4 `wsp_fusion.model.CIFARResNet18` instances in eval() mode on the active device.
        model_class_subsets: List of 4 lists specifying which 40 classes each model trained on.
        unlabeled_images: Float32 tensor of shape [N, 3, 32, 32] in [0.0, 1.0] (unlabeled).

    Returns:
        A valid CIFARResNet18 state_dict matching exact keys, shapes, and dense strided layout:
        - named parameters: dense strided finite torch.float32 with max absolute value <= 1e5
        - floating buffers: dense strided finite torch.float32 (with BatchNorm running_var >= 0)
        - integer bookkeeping buffers (num_batches_tracked): dense strided non-negative
          integer tensors fitting in signed int64
    """
    # Starter no-op baseline: returns Model 0 unchanged (covers only classes 0..39).
    return {k: v.detach().cpu().clone() for k, v in models[0].state_dict().items()}
