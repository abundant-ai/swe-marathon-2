"""Entry point of wallet-runs: importing the modules registers their handlers."""

from . import batch
from .app import SERVICE

__all__ = ["SERVICE", "batch"]
