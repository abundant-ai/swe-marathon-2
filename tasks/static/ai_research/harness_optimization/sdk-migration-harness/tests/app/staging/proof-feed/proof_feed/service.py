"""Entry point of proof-feed: importing the modules registers their handlers."""

from . import consumers, handlers
from .app import SERVICE

__all__ = ["SERVICE", "consumers", "handlers"]
