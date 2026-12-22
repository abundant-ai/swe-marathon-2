"""Isolated offline Docker reference desktop and frozen task staging."""

from __future__ import annotations

import asyncio
import hashlib
import re
import subprocess
import tarfile
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import uuid4

# Copy only runtime task inputs — never author checks, scripts or credentials.
TASK_INPUTS = ("instruction.md", "task.toml", "tests", "environment", "solution")

DISPLAY = ":99"
DISPLAY_START = (
    "Xvfb :99 -screen 0 1680x950x24 -nolisten tcp >/tmp/display.log 2>&1 </dev/null &"
)
CAPTURE = (
    'python3 -c "from PIL import ImageGrab; import sys; '
    "ImageGrab.grab().save(sys.stdout.buffer,'PNG')\" "
    "2>/dev/null || import -window root png:-"
)


def iter_task_files(task: Path, roots: tuple[str, ...] = TASK_INPUTS) -> list[Path]:
    """Return regular task files in deterministic order, rejecting top-level symlinks."""
    files: list[Path] = []
    for name in roots:
        root = task / name
        if root.is_symlink():
            raise ValueError(f"Unexpected symlink: {name}")
        if not root.exists():
            continue
        candidates = sorted(root.rglob("*")) if root.is_dir() else [root]
        for path in candidates:
            if path.is_symlink() or not path.is_file():
                continue
            if "__pycache__" not in path.relative_to(task).parts:
                files.append(path)
    return files


def _hash_files(task: Path, files: list[Path]) -> str:
    digest = hashlib.sha256()
    for path in files:
        digest.update(path.relative_to(task).as_posix().encode() + b"\0")
        with path.open("rb") as stream:
            digest.update(hashlib.file_digest(stream, "sha256").digest())
    return digest.hexdigest()[:16]


def digest_paths(task: Path, roots: tuple[str, ...] = TASK_INPUTS) -> str:
    """Hash the selected task roots deterministically."""
    return _hash_files(task, iter_task_files(task, roots))


def shared_exec_digest(task: Path) -> str:
    """Hash shared runtime execution files (launchers, helpers, context, fixtures, solution).

    Excludes individual session TOMLs under tests/cua/sessions/ so editing one session
    does not invalidate unrelated sessions, while editing any launcher, reset script,
    helper, fixture, context or solution invalidates all affected caches.
    """
    files = []
    for path in iter_task_files(
        task, ("task.toml", "tests", "environment", "solution")
    ):
        rel = path.relative_to(task).parts
        if rel[:3] == ("tests", "cua", "sessions") and path.suffix == ".toml":
            continue
        files.append(path)
    return _hash_files(task, files)


def write_snapshot(task: Path, target: Path) -> Path:
    """Pack regular runtime task files into a tar file safe for parallel container reads."""
    with tarfile.open(target, mode="w") as archive:
        for path in iter_task_files(task):
            archive.add(path, path.relative_to(task).as_posix(), recursive=False)
    return target


def image_id(image: str) -> str:
    """Resolve a trusted local Docker image digest without pulling or building."""
    result = subprocess.run(
        ["docker", "image", "inspect", "--format", "{{.Id}}", "--", image],
        check=False,
        capture_output=True,
        text=True,
        timeout=20,
    )
    digest = result.stdout.strip()
    if result.returncode or not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
        raise ValueError(
            "Reference image unavailable. Check Docker and the local image name."
        )
    return digest


def _start_container(name: str, archive_path: Path, image: str) -> None:
    subprocess.run(
        [
            "docker",
            "run",
            "--rm",
            "--name",
            name,
            "--pull=never",
            "--network=none",
            "--security-opt=no-new-privileges",
            "--pids-limit=512",
            "--memory=6g",
            "--cpus=4",
            "--shm-size=512m",
            "--detach",
            "-w",
            "/task",
            "-e",
            f"DISPLAY={DISPLAY}",
            "--entrypoint",
            "/bin/bash",
            image,
            "-c",
            "exec sleep 15000",
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        timeout=30,
    )
    with archive_path.open("rb") as stream:
        subprocess.run(
            ["docker", "exec", "-i", name, "tar", "-xf", "-"],
            stdin=stream,
            check=True,
            timeout=120,
        )


def _stop_container(name: str) -> None:
    subprocess.run(
        ["docker", "rm", "-f", name],
        check=False,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=30,
    )


@asynccontextmanager
async def desktop(archive_path: Path, image: str):
    """Run one fresh, disconnected container with /task staged and no host mounts."""
    name = "cua-qa-" + uuid4().hex
    try:
        await asyncio.to_thread(_start_container, name, archive_path, image)

        async def execute(command: str, limit: int = 12000) -> tuple[int, bytes]:
            process = await asyncio.create_subprocess_exec(
                "docker",
                "exec",
                name,
                "timeout",
                "60",
                "bash",
                "-c",
                command,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
            )
            try:
                async with asyncio.timeout(70):
                    data = bytearray()
                    while chunk := await process.stdout.read(65536):
                        data.extend(chunk[: max(0, limit - len(data))])
                    return await process.wait(), bytes(data)
            finally:
                if process.returncode is None:
                    process.kill()
                    await process.wait()

        yield execute
    finally:
        await asyncio.to_thread(_stop_container, name)
