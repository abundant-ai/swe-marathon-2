"""Build a submitted learner in an unprivileged child process.

The submission's Python code runs only here: a child process with its own
user, no inherited environment and resource limits imports the package,
traces the three functions and writes serialised programs. The parent reads
those files as data and never imports the submission.
"""

from __future__ import annotations

import json
import os
import pwd
import resource
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

from verifier.contracts import EvaluationError

MAX_PROGRAM_BYTES = 16 * 1024 * 1024
SANDBOX_USER = "sandbox"
PROGRAMS = ("init", "act", "update")


def _identity() -> tuple[int, int] | None:
    """Return the sandbox user's uid and gid when running as root, else ``None``."""
    if os.geteuid() != 0:
        return None
    try:
        entry = pwd.getpwnam(SANDBOX_USER)
    except KeyError as error:
        raise EvaluationError(
            f"user {SANDBOX_USER!r} does not exist in the image"
        ) from error
    return entry.pw_uid, entry.pw_gid


def _demote(identity: tuple[int, int] | None, cpu_seconds: int):
    """Return a pre-exec hook that drops privileges and sets resource limits."""

    def apply() -> None:
        os.setsid()
        resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds))
        resource.setrlimit(
            resource.RLIMIT_FSIZE, (MAX_PROGRAM_BYTES, MAX_PROGRAM_BYTES)
        )
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        if identity is not None:
            os.setgroups([])
            os.setgid(identity[1])
            os.setuid(identity[0])

    return apply


def _read_program(path: Path) -> bytes:
    """Read one program file as data, refusing links, non-files and oversized files."""
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_PROGRAM_BYTES:
            raise ValueError(f"{path.name} is not a regular file within the size limit")
        return os.read(descriptor, info.st_size)
    finally:
        os.close(descriptor)


def build_programs(
    app_root: Path,
    trusted_root: Path,
    learner: str,
    observation_shape: tuple[int, ...],
    action: dict,
    total_steps: int,
    timeout_sec: int,
) -> tuple[dict[str, bytes] | None, str]:
    """Export one learner for one task shape inside the sandbox.

    Args:
        app_root: Directory holding the learner package.
        trusted_root: Directory holding the pristine ``runner`` package, placed
            first on the child's import path.
        learner: Package name exporting ``make_learner``.
        observation_shape: Presented observation shape.
        action: JSON description of the presented action space.
        total_steps: Run length passed to the learner.
        timeout_sec: Wall-clock limit for the child.

    Returns:
        ``(programs, "")`` on success, or ``(None, reason)`` when the
        submission failed to build.

    Raises:
        EvaluationError: The sandbox itself could not be set up.
    """
    identity = _identity()
    workdir = Path(tempfile.mkdtemp(prefix="build-"))
    try:
        if identity is not None:
            os.chown(workdir, identity[0], identity[1])
        job = {
            "learner": learner,
            "paths": [str(trusted_root), str(app_root)],
            "observation_shape": list(observation_shape),
            "action": action,
            "total_steps": total_steps,
            "out": str(workdir),
        }
        environment = {
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "HOME": str(workdir),
            "TMPDIR": str(workdir),
            "JAX_PLATFORMS": "cpu",
            "OMP_NUM_THREADS": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        try:
            completed = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    "-X",
                    f"pycache_prefix={workdir / 'pycache'}",
                    str(trusted_root / "runner" / "export_job.py"),
                ],
                input=json.dumps(job).encode(),
                capture_output=True,
                cwd=workdir,
                env=environment,
                timeout=timeout_sec,
                preexec_fn=_demote(identity, timeout_sec),
                check=False,
            )
        except subprocess.TimeoutExpired:
            return None, f"building the learner took longer than {timeout_sec} seconds"
        if completed.returncode != 0:
            tail = completed.stderr.decode(errors="replace").strip().splitlines()[
                -1:
            ] or ["no error output"]
            return None, f"building the learner failed: {tail[0][:300]}"
        try:
            return {
                name: _read_program(workdir / f"{name}.bin") for name in PROGRAMS
            }, ""
        except (OSError, ValueError) as error:
            return None, f"building the learner produced unusable programs: {error}"
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
