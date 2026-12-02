"""Inspect the freshly transferred game source before any submitted program runs."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path


class RejectedSubmission(ValueError):
    """The transferred candidate files cannot safely supply the requested project."""


def inspect_project(root: Path) -> None:
    """Validate the required editable UE descriptor and contain all project links.

    Call in the fresh verifier before starting any game or build processes. It is
    safe to resolve paths while the artifact is quiescent. Only inspect file types
    and parse the descriptor; build scripts and asset metadata execute elsewhere.

    Args:
        root: Harbor's transferred artifact directory, separate from verifier data.

    Raises:
        RuntimeError: The transport did not deliver a directory at the declared path.
        RejectedSubmission: Files are missing, point outside the project, or cannot
            constitute an Unreal project. An empty transferred directory is a no-op.
        OSError: The verifier cannot read the transferred data.
    """
    if root.is_symlink():
        raise RejectedSubmission("The project root is a symlink.")
    if not root.is_dir():
        raise RuntimeError("Artifact transfer did not produce the project directory.")
    root = root.resolve()
    for parent, folders, files in os.walk(
        root, followlinks=False, onerror=_raise_walk_error
    ):
        for name in folders + files:
            path = Path(parent, name)
            mode = path.lstat().st_mode
            if stat.S_ISLNK(mode):
                try:
                    resolved = path.resolve(strict=True)
                except (FileNotFoundError, RuntimeError) as exc:
                    raise RejectedSubmission(
                        f"Unresolvable link: {path.relative_to(root)}"
                    ) from exc
                if not resolved.is_relative_to(root):
                    raise RejectedSubmission(f"External link: {path.relative_to(root)}")
            elif not (stat.S_ISDIR(mode) or stat.S_ISREG(mode)):
                raise RejectedSubmission(
                    f"Unsupported special file: {path.relative_to(root)}"
                )
    descriptor = root / "BattleRoyale.uproject"
    if not descriptor.is_file():
        raise RejectedSubmission("No BattleRoyale.uproject in the transferred project.")
    try:
        data = json.loads(descriptor.read_text(encoding="utf-8-sig"))
    except (UnicodeError, ValueError) as exc:
        raise RejectedSubmission("Invalid Unreal project descriptor JSON.") from exc
    if not isinstance(data, dict):
        raise RejectedSubmission("The Unreal project descriptor must be a JSON object.")
    for script in ("build.sh", "play.sh"):
        if not (root / script).is_file():
            raise RejectedSubmission(f"Missing requested script {script}.")


def _raise_walk_error(error: OSError) -> None:
    """Propagate unreadable transfer directories from os.walk.

    Args:
        error: Filesystem failure raised during verifier inspection.

    Raises:
        OSError: The original failure, rather than silently omitting a subtree.
    """
    raise error
