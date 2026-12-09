"""Entry point of booking-desk: importing the modules registers their handlers."""

from . import handlers
from .app import SERVICE

__all__ = ["SERVICE", "handlers"]
