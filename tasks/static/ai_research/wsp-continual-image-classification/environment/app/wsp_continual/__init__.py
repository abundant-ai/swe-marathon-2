"""Weight-Space Programming for Continual Image Classification."""

from .model import NUM_BASE_CLASSES, NUM_TOTAL_CLASSES, CIFARResNet18, load_checkpoint
from .stream_types import StageSpec, StreamMeta, SupportBatch

__all__ = [
    "NUM_BASE_CLASSES",
    "NUM_TOTAL_CLASSES",
    "CIFARResNet18",
    "StageSpec",
    "StreamMeta",
    "SupportBatch",
    "load_checkpoint",
]
