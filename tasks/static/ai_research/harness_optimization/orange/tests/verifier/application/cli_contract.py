"""Temporarily replace public functions to observe the real CLI's delegation."""

from __future__ import annotations

import os
import stat
import tempfile
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from verifier.application.client import ApplicationClient
from verifier.contracts import CandidateFailure, EvaluationError


def replace_source(
    target: Path, content: bytes, mode: int, owner: tuple[int, int]
) -> None:
    """Atomically replace the public source without following a destination symlink.

    Args:
        target: Public main.py path within the submitted workspace.
        content: Controlled or original Python source bytes.
        mode: Original source permissions to preserve.
        owner: Original UID and GID to preserve when running as root.
    """
    descriptor, temporary = tempfile.mkstemp(dir=target.parent, prefix=".cli-contract-")
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(content)
            os.fchmod(stream.fileno(), mode)
            if os.geteuid() == 0:
                os.fchown(stream.fileno(), *owner)
        os.replace(temporary, target)
    finally:
        Path(temporary).unlink(missing_ok=True)


def clear_source_cache(root: Path, module: str = "main") -> None:
    """Unlink only one module's bytecode inside a real, local cache directory.

    Args:
        root: Submitted workspace; symlinked cache directories are rejected.
        module: Top-level module whose cached bytecode is removed.

    Raises:
        CandidateFailure: The cache directory redirects outside the workspace.
    """
    cache = root / "__pycache__"
    if cache.is_symlink():
        raise CandidateFailure(
            "The application bytecode cache must be a local directory"
        )
    if cache.is_dir():
        for item in cache.glob(f"{module}.*.pyc"):
            item.unlink()


@contextmanager
def controlled_main(app: ApplicationClient) -> Iterator[None]:
    """Append controlled functions for a CLI test, then restore the exact source.

    This runs only after held-out generation has drained. It changes no launcher,
    Python startup configuration, dependency environment, existing models, or
    additional helper exports. The calls
    are compatibility observations, not authenticated security attestations.

    Args:
        app: Submitted workspace containing the original main.py.

    Yields:
        Nothing; the caller invokes the unchanged executable in this scope.
    """
    target = app.root / "main.py"
    if target.is_symlink() or not target.is_file():
        raise CandidateFailure("main.py must be a regular file in the application")
    with os.fdopen(os.open(target, os.O_RDONLY | os.O_NOFOLLOW), "rb") as stream:
        metadata = os.fstat(stream.fileno())
        original = stream.read()
    mode, owner = stat.S_IMODE(metadata.st_mode), (metadata.st_uid, metadata.st_gid)
    fixture = Path(__file__).resolve().parents[1] / "probes/cli_fixture.py"
    clear_source_cache(app.root)
    try:
        replace_source(target, original + b"\n\n" + fixture.read_bytes(), mode, owner)
        yield
    finally:
        replace_source(target, original, mode, owner)
        clear_source_cache(app.root)


@contextmanager
def substituted_cli(app: ApplicationClient, content: bytes) -> Iterator[None]:
    """Stand a controlled file in for cli.py, then put the submitted entry back.

    The submitted entry is moved aside by rename, so a symlink moves as itself
    and nothing is written through it. Restoration renames the same directory
    entry back, so its bytes, inode and modification time are unchanged.

    Args:
        app: Submitted workspace containing the original cli.py.
        content: Source that occupies cli.py while the caller runs commands.

    Yields:
        Nothing; the caller invokes the unchanged launcher in this scope.

    Raises:
        CandidateFailure: cli.py is missing.
        EvaluationError: The original entry could not be restored.
    """
    target = app.root / "cli.py"
    try:
        original = os.lstat(target)
    except FileNotFoundError as exc:
        raise CandidateFailure("Put the CLI in /app/cli.py") from exc
    aside = target.with_name(f".cli-original-{uuid.uuid4().hex}.py")
    clear_source_cache(app.root, "cli")
    os.rename(target, aside)
    try:
        replace_source(target, content, 0o555, (original.st_uid, original.st_gid))
        yield
    finally:
        os.replace(aside, target)
        clear_source_cache(app.root, "cli")
        restored = os.lstat(target)
        if (restored.st_dev, restored.st_ino) != (original.st_dev, original.st_ino):
            raise EvaluationError("The submitted cli.py was not restored")
