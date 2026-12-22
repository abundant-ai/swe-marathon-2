"""A fresh, disconnected reference desktop per pre-trial session."""

from __future__ import annotations

import asyncio
import re
import subprocess
import tarfile
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

# Copy the task contract, never the author's local automation or credentials.
INPUTS = ("instruction.md", "task.toml", "tests", "environment", "solution")


def snapshot(task: Path, stream) -> None:
    """Stage regular files only. Never follow an uploaded link into the host."""
    with tarfile.open(fileobj=stream, mode="w") as archive:
        for name in INPUTS:
            root = task / name
            if root.is_symlink():
                raise ValueError(f"Unexpected symlink: {name}")
            for path in sorted(root.rglob("*")) if root.is_dir() else [root]:
                if path.is_symlink() or not path.is_file():
                    continue
                relative = path.relative_to(task)
                if "__pycache__" not in relative.parts:
                    archive.add(path, str(relative), recursive=False)
    stream.seek(0)


def image_id(image: str) -> str:
    """Resolve a trusted local tag once. Never build or pull an uploaded recipe."""
    result = subprocess.run(
        ["docker", "image", "inspect", "--format", "{{.Id}}", "--", image],
        capture_output=True,
        check=False,
        text=True,
        timeout=20,
    )
    digest = result.stdout.strip()
    if result.returncode or not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
        raise ValueError(
            "Reference image unavailable. Check Docker and the local image name."
        )
    return digest


@contextmanager
def desktop(archive, image: str):
    """The model has no host shell, bind mounts, socket or provider environment."""
    name = "cua-check-" + uuid4().hex
    try:
        archive.seek(0)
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
                "DISPLAY=:99",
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
        subprocess.run(
            ["docker", "exec", "-i", name, "tar", "-xf", "-"],
            stdin=archive,
            check=True,
            timeout=120,
        )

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
        subprocess.run(
            ["docker", "rm", "-f", name],
            check=False,
            stdout=subprocess.DEVNULL,
            timeout=30,
        )
