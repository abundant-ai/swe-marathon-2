"""Typed metadata contracts passed by the streaming evaluation harness to ContinualWeightEditor."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import torch


@dataclass
class StreamMeta:
    num_total_classes: int
    base_classes: list[int]
    stage0_cal_images: torch.Tensor  # [N, 3, 32, 32] float32 in [0, 1], UNLABELED
    rgb_mean_stage0: torch.Tensor  # [3]
    rgb_cov_stage0: torch.Tensor  # [3, 3]
    device: str = "cuda"


@dataclass
class StageSpec:
    stage_id: str
    mode: str  # "unlabeled_tta" | "class_incremental" | "rule_revision"
    description: str
    new_classes: list[int] = field(default_factory=list)
    anomaly_class: int | None = None
    affected_classes: list[int] = field(default_factory=list)
    non_iid: bool = False
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class SupportBatch:
    images: torch.Tensor  # [B, 3, 32, 32] float32 in [0, 1]
    labels: torch.Tensor  # [B] int64
