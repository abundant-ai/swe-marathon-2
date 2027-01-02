"""Process-wide state shared by the SDK modules: the platform fake when one is installed."""

from __future__ import annotations

import datetime as _dt
import logging

log = logging.getLogger("wharfline")

platform = None  # a wharfline.testing Platform while a test or replay runs


def utcnow() -> _dt.datetime:
    if platform is not None:
        return platform.now
    return _dt.datetime.now(_dt.UTC)


def new_event_id() -> str:
    if platform is not None:
        return platform.next_id("ev")
    import uuid

    return "ev_" + uuid.uuid4().hex[:12]
