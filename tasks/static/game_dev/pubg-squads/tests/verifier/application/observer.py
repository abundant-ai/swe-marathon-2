"""Install a read-only engine probe and safely import optional corroborating measurements."""

from __future__ import annotations

import json
import os
import shutil
import stat
import time
from pathlib import Path
from typing import Any


def add_observer(project: Path) -> None:
    """Add the private observer to the disposable build without editing the original submission.

    Args:
        project: Fresh source transfer previously checked for contained symlinks.

    Raises:
        RuntimeError: The verifier cannot install its independently named observer.
    """
    plugins = project / "Plugins"
    if plugins.is_symlink():
        raise RuntimeError(
            "Cannot install verifier plugin through a linked Plugins directory"
        )
    plugins.mkdir(exist_ok=True)
    dest = plugins / "SquadPlayObserve"
    if dest.exists() or dest.is_symlink():
        raise RuntimeError("Verifier observer plugin name is already occupied")
    shutil.copytree(Path(__file__).resolve().parents[2] / "observer", dest)
    descriptor = project / "BattleRoyale.uproject"
    old = json.loads(descriptor.read_text(encoding="utf-8-sig"))
    entries = old.setdefault("Plugins", [])
    if not isinstance(entries, list) or any(
        isinstance(e, dict) and e.get("Name") == "SquadPlayObserve" for e in entries
    ):
        raise RuntimeError("Cannot merge private observer into Unreal project plugins")
    entries.append({"Name": "SquadPlayObserve", "Enabled": True})
    descriptor.write_text(json.dumps(old, indent=2) + "\n")


def measurement(directory: Path) -> dict[str, Any] | None:
    """Read a bounded, regular engine sample as advisory data for a live screenshot.

    Args:
        directory: Supervisor-created source directory for this seat's probe.

    Returns:
        A recent engine report or None when unavailable. This input alone never establishes a pass.
    """
    try:
        fd = os.open(
            directory / "sample.json", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        )
    except (FileNotFoundError, OSError):
        return None
    with os.fdopen(fd, "rb") as handle:
        status = os.fstat(handle.fileno())
        if (
            not stat.S_ISREG(status.st_mode)
            or not 0 < status.st_size <= 524288
            or not 0 <= time.time() - status.st_mtime <= 2.0
        ):
            return None
        data = handle.read(524288)
    try:
        item = json.loads(data)
    except (ValueError, UnicodeError, RecursionError):
        return None
    if (
        not isinstance(item, dict)
        or type(item.get("seq")) is not int
        or not isinstance(item.get("roster"), list)
        or not isinstance(item.get("pawns"), list)
    ):
        return None
    return item
