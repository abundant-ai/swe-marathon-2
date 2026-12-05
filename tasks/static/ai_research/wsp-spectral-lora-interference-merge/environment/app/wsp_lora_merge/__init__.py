"""Zero-gradient Weight-Space Programming package for multi-domain LoRA merging."""

from .lora import (
    apply_adapter_to_state_dict,
    load_adapter,
    load_all_adapters,
    materialize_adapter_deltas,
)
from .model import NUM_CLASSES, CIFARResNet18, load_checkpoint

__all__ = [
    "NUM_CLASSES",
    "CIFARResNet18",
    "apply_adapter_to_state_dict",
    "load_adapter",
    "load_all_adapters",
    "load_checkpoint",
    "materialize_adapter_deltas",
]
