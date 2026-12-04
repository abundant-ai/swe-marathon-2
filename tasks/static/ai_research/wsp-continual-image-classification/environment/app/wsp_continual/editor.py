"""Starter skeleton for the zero-gradient Continual Weight-Space Editor.

Replace the placeholder methods in `ContinualWeightEditor` with your closed-form
Weight-Space Programming implementation.

Note: `/app/eval_dev.py` is a local functional benchmark on disjoint dev data under
`torch.no_grad()`. Full evaluation enforces the complete runtime constraints:
  1. ZERO gradient descent / backpropagation / PyTorch optimizers / subprocess spawning.
  2. Weights-only evaluation: after every callback (including `begin_tta_stream`), ONLY
     the numeric `state_dict()` tensors (exact `CIFARResNet18` keys/shapes, exact `float32`
     with finite values `|w| <= 1e5` on float slots, non-negative integer dtype on
     `num_batches_tracked`) are loaded into a brand-new `CIFARResNet18` instance.
  3. Compact state budget: retained tensor/array/buffer storage reachable from the editor
     must stay `<= 24 MiB` after initialization and after every stage.
"""

from __future__ import annotations

from collections.abc import Iterator

import torch
from torch import nn

from .stream_types import StageSpec, StreamMeta, SupportBatch


class ContinualWeightEditor:
    """Online Weight-Space Programming editor for CIFARResNet18."""

    def __init__(self, base_model: nn.Module, meta: StreamMeta):
        self.device = torch.device(meta.device)
        # TODO: Precompute compact Stage-0 weight-space statistics from `base_model`
        # and unlabeled `meta.stage0_cal_images` (staying within the 24 MiB state budget).

    def begin_tta_stream(
        self, model: nn.Module, stage: StageSpec
    ) -> dict[str, torch.Tensor] | None:
        """Called unconditionally once at the start of each unlabeled TTA stream.

        Return `model.state_dict()` or mutate `model` in place and return `None`.
        """
        return None

    def on_unlabeled_batch(
        self,
        model: nn.Module,
        batch_x: torch.Tensor,
        stage: StageSpec,
    ) -> dict[str, torch.Tensor] | None:
        """Called online after each unlabeled mini-batch `batch_x` [B, 3, 32, 32] in [0, 1].

        Modify `model` weights/buffers in closed form (zero gradients) to adapt to
        non-stationary and potentially non-IID (class-correlated) domain shifts.
        Return `model.state_dict()` or mutate `model` in place and return `None`.
        """
        return None

    def adapt_incremental_session(
        self,
        model: nn.Module,
        stage: StageSpec,
        support_stream: Iterator[SupportBatch],
    ) -> dict[str, torch.Tensor] | None:
        """Called sequentially for each class-incremental continual learning session (+10 new classes).

        `support_stream` yields streaming mini-batches containing ONLY the newly introduced classes
        for this session (zero old-class images). Update `model` weights directly in closed form
        to accurately classify all active classes while retaining Stage-0 and earlier sessions.
        """
        for _ in support_stream:
            pass
        return None

    def adapt_rule_revision(
        self,
        model: nn.Module,
        stage: StageSpec,
        support_stream: Iterator[SupportBatch],
    ) -> dict[str, torch.Tensor] | None:
        """Called for continual visual inspection rule revision (routing anomalous variants to
        `stage.anomaly_class` while preserving clean classification accuracy with minimal false
        positives).
        """
        for _ in support_stream:
            pass
        return None
