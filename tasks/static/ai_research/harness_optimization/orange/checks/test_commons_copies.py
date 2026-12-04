"""Keep this task's copies of the shared modules identical to commons/shared/."""

from __future__ import annotations

import importlib.util
from pathlib import Path

COMMONS = Path(__file__).resolve().parents[2] / "commons"


def test_shared_module_copies_are_current() -> None:
    """Fail when a copy was edited here, or the original changed without a sync.

    The shared modules are copied into each task because a task is built from
    its own directory. Edit the original and run `python commons/sync.py`.
    """
    spec = importlib.util.spec_from_file_location("commons_sync", COMMONS / "sync.py")
    assert spec and spec.loader
    sync = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sync)
    assert sync.stale() == [], "Run commons/sync.py"
