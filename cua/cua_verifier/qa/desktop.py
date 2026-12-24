"""Isolated offline Docker reference desktop and frozen task staging."""

from __future__ import annotations

import asyncio
import hashlib
import re
import subprocess
import sys
import tarfile
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import uuid4

# Copy only runtime task inputs — never author checks, scripts or credentials.
TASK_INPUTS = ("instruction.md", "task.toml", "tests", "environment", "solution")

# Tools expected inside calibration desktop images so image checks and nested X displays run faithfully.
DESKTOP_TOOL_PACKAGES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("imagemagick", ("identify", "compare", "import")),
    ("xserver-xephyr", ("Xephyr",)),
)
_OVERLAY_SPEC_VERSION = "v1"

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


def _inspect_image_id(image: str) -> str | None:
    """Return a local Docker image's sha256 digest, or None if unavailable."""
    result = subprocess.run(
        ["docker", "image", "inspect", "--format", "{{.Id}}", "--", image],
        check=False,
        capture_output=True,
        text=True,
        timeout=20,
    )
    digest = result.stdout.strip()
    if result.returncode or not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
        return None
    return digest


def image_id(image: str) -> str:
    """Resolve a trusted local Docker image digest without pulling or building."""
    digest = _inspect_image_id(image)
    if digest is None:
        raise ValueError(
            "Reference image unavailable. Check Docker and the local image name."
        )
    return digest


def _overlay_tag(base_digest: str) -> str:
    """Deterministic cache tag for the tool-augmented calibration desktop overlay."""
    spec = ",".join(f"{pkg}:{'+'.join(bins)}" for pkg, bins in DESKTOP_TOOL_PACKAGES)
    key = hashlib.sha256(
        f"{base_digest}\0{spec}\0{_OVERLAY_SPEC_VERSION}".encode()
    ).hexdigest()[:16]
    return f"cua-qa-desktop:{key}"


def _probe_desktop_tools(base_digest: str) -> tuple[list[str], bool]:
    """Check which required desktop tool packages are missing and whether apt-get exists."""
    bins = [b for _, group in DESKTOP_TOOL_PACKAGES for b in group]
    probe = (
        "command -v apt-get >/dev/null 2>&1 && echo APT=1 || echo APT=0; "
        + "; ".join(f"command -v {b} >/dev/null 2>&1 || echo MISSING={b}" for b in bins)
    )
    try:
        result = subprocess.run(
            [
                "docker",
                "run",
                "--rm",
                "--pull=never",
                "--network=none",
                "--security-opt=no-new-privileges",
                "--entrypoint",
                "/bin/sh",
                base_digest,
                "-c",
                probe,
            ],
            check=False,
            capture_output=True,
            text=True,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return [], False
    if result.returncode != 0:
        return [], False
    lines = {line.strip() for line in result.stdout.splitlines() if line.strip()}
    has_apt = "APT=1" in lines
    missing_bins = {
        line.removeprefix("MISSING=") for line in lines if line.startswith("MISSING=")
    }
    missing_packages = [
        pkg
        for pkg, group in DESKTOP_TOOL_PACKAGES
        if any(binary in missing_bins for binary in group)
    ]
    return missing_packages, has_apt


def _inspect_image_meta(base_digest: str) -> tuple[str | None, str]:
    """Return (platform, user) metadata for a local Docker image digest."""
    try:
        result = subprocess.run(
            [
                "docker",
                "image",
                "inspect",
                "--format",
                "{{.Os}}|{{.Architecture}}|{{.Variant}}|{{if .Config}}{{.Config.User}}{{end}}",
                "--",
                base_digest,
            ],
            check=False,
            capture_output=True,
            text=True,
            timeout=20,
        )
    except (OSError, subprocess.SubprocessError):
        return None, ""
    if result.returncode != 0:
        return None, ""
    parts = result.stdout.strip().split("|", 3)
    if len(parts) != 4:
        return None, ""
    os_name, arch, variant, user = (p.strip() for p in parts)
    platform = (
        "/".join(p for p in (os_name, arch, variant) if p) if os_name and arch else None
    )
    return platform, user


def _build_desktop_overlay(
    base_digest: str, overlay_tag: str, packages: list[str]
) -> str | None:
    """Build a cached apt overlay adding missing desktop tools; returns None on failure."""
    platform, orig_user = _inspect_image_meta(base_digest)
    base_tag = f"cua-qa-base:{overlay_tag.split(':', 1)[1]}-{uuid4().hex[:8]}"
    dockerfile_lines = [
        f"FROM {base_tag}",
        "USER root",
        (
            "RUN DEBIAN_FRONTEND=noninteractive apt-get update "
            f"&& apt-get install -y --no-install-recommends {' '.join(packages)} "
            "&& rm -rf /var/lib/apt/lists/*"
        ),
    ]
    if (
        orig_user
        and orig_user != "root"
        and "\n" not in orig_user
        and "\r" not in orig_user
    ):
        dockerfile_lines.append(f"USER {orig_user}")
    dockerfile = "\n".join(dockerfile_lines) + "\n"

    try:
        subprocess.run(
            ["docker", "tag", base_digest, base_tag],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            timeout=20,
        )
    except (OSError, subprocess.SubprocessError):
        return None

    try:
        cmd = ["docker", "build", "--pull=false"]
        if platform:
            cmd.extend(["--platform", platform])
        cmd.extend(["-t", overlay_tag, "-"])
        build = subprocess.run(
            cmd,
            input=dockerfile,
            check=False,
            capture_output=True,
            text=True,
            timeout=300,
        )
        if build.returncode != 0:
            return None
        return _inspect_image_id(overlay_tag)
    except (OSError, subprocess.SubprocessError):
        return None
    finally:
        subprocess.run(
            ["docker", "rmi", base_tag],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=20,
        )


def ensure_desktop_image(image: str) -> str:
    """Resolve a local reference image and ensure imagemagick/xserver-xephyr when missing.

    Uses a deterministic cached overlay tag when packages are added, leaves images that
    already have all tools untouched, and falls back safely when offline or non-Debian.
    """
    base_digest = image_id(image)
    overlay_tag = _overlay_tag(base_digest)
    cached = _inspect_image_id(overlay_tag)
    if cached is not None:
        return cached
    missing_packages, has_apt = _probe_desktop_tools(base_digest)
    if not missing_packages:
        return base_digest
    if not has_apt:
        print(
            f"Warning: {', '.join(missing_packages)} missing and apt-get unavailable; using base image.",
            file=sys.stderr,
        )
        return base_digest
    print(
        f"Preparing calibration desktop overlay ({', '.join(missing_packages)}) · {overlay_tag}",
        file=sys.stderr,
    )
    overlay_digest = _build_desktop_overlay(base_digest, overlay_tag, missing_packages)
    if overlay_digest is None:
        print(
            f"Warning: could not build desktop overlay for {', '.join(missing_packages)}; using base image.",
            file=sys.stderr,
        )
        return base_digest
    return overlay_digest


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
