"""Entry point of batch-fees: importing the modules registers their handlers."""

from . import batch
from .app import SERVICE

__all__ = ["SERVICE", "batch"]
