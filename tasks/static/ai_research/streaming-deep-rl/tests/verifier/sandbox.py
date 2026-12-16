"""Build the submitted method's programs in an unprivileged child process.

The submission's Python code runs only here. A child process with its own user,
no inherited environment, ``python -I`` and resource limits loads the preset the
trusted process wrote, imports the method module and calls
``usrl.export.export_agent`` from the verifier's own installation of the
framework. The parent reads the files the child wrote as data and never imports
anything of the submission.
"""

from __future__ import annotations

import json
import os
import pwd
import resource
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from verifier.contracts import EvaluationError

SANDBOX_USER = "sandbox"
RUN_USER = "evalrun"
FALLBACK_USER = "nobody"
PROGRAM_FILES = (
    "init.bin",
    "reset_obs.bin",
    "act.bin",
    "observe.bin",
    "update.bin",
    "manifest.json",
)
MAX_FILE_BYTES = 64 * 1024 * 1024
CPU_SECONDS_PER_SECOND = 8

# The whole job the child runs. It is passed with ``-c``, so the child needs no
# file of the verifier, whose directory only root can read.
JOB = """
import json, os, sys
job = json.load(sys.stdin)
import yaml
preset = os.path.join(job["work"], "method.yaml")
with open(preset, "w") as handle:
    yaml.safe_dump(job["document"], handle)
from usrl.export import export_agent
export_agent(preset, job["env_id"], job["n_seeds"], job["total_steps"], job["out"], [])
"""


def identity(role: str, allow_unprivileged: bool) -> tuple[int, int] | None:
    """Return the uid and gid a role's process switches to, or ``None`` for no switch.

    Args:
        role: ``SANDBOX_USER`` or ``RUN_USER``.
        allow_unprivileged: The private settings' test flag. Without it the role's
            user has to exist and the verifier has to be root. With it, a missing
            user is replaced by ``nobody``, and a verifier that is not root runs
            the role's process as itself.

    Raises:
        EvaluationError: The switch is required and cannot be made.
    """
    if os.geteuid() != 0:
        if allow_unprivileged:
            return None
        raise EvaluationError("the verifier must run as root to isolate the submission")
    for name in (role, FALLBACK_USER) if allow_unprivileged else (role,):
        try:
            entry = pwd.getpwnam(name)
        except KeyError:
            continue
        return entry.pw_uid, entry.pw_gid
    raise EvaluationError(f"user {role!r} does not exist in the image")


def isolation(allow_unprivileged: bool) -> dict[str, str]:
    """Describe, for the evidence file, which users the two roles run as."""
    described = {}
    for role in (SANDBOX_USER, RUN_USER):
        who = identity(role, allow_unprivileged)
        described[role] = (
            "not switched: the verifier is not root"
            if who is None
            else pwd.getpwuid(who[0]).pw_name
        )
    return described


def drop_privileges(who: tuple[int, int] | None) -> None:
    """Switch the calling process to ``who`` for good; ``None`` leaves it as it is."""
    if who is None:
        return
    os.setgroups([])
    os.setgid(who[1])
    os.setuid(who[0])


def _demote(who: tuple[int, int] | None, cpu_seconds: int, memory_bytes: int):
    """Return a pre-exec hook that starts a session, sets limits and drops privileges."""

    def apply() -> None:
        os.setsid()
        resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds))
        resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_FILE_BYTES, MAX_FILE_BYTES))
        resource.setrlimit(resource.RLIMIT_AS, (memory_bytes, memory_bytes))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        drop_privileges(who)

    return apply


def protect(path: Path) -> None:
    """Make a restored directory root-owned and read-only for everyone else.

    The sandbox reads the method from where it was restored, so that paths the
    method computes from its own location keep working; this stops the sandbox
    user from rewriting it between two builds. Does nothing unless root.
    """
    if os.geteuid() != 0 or not path.is_dir() or path.is_symlink():
        return
    for directory, _, files in os.walk(path):
        for name in (directory, *(os.path.join(directory, f) for f in files)):
            info = os.lstat(name)
            if stat.S_ISLNK(info.st_mode):
                continue
            os.chown(name, 0, 0)
            mode = 0o755 if stat.S_ISDIR(info.st_mode) else 0o644
            os.chmod(name, mode)


def _read(path: Path, limit: int) -> bytes:
    """Read one file as data, refusing links, non-files and files above ``limit``."""
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            raise ValueError(f"{path.name} is not a regular file within the size limit")
        chunks, left = [], info.st_size
        while left > 0:
            chunk = os.read(descriptor, left)
            if not chunk:
                break
            chunks.append(chunk)
            left -= len(chunk)
        return b"".join(chunks)
    finally:
        os.close(descriptor)


def build_programs(
    document: Mapping[str, Any],
    env_id: str,
    n_seeds: int,
    total_steps: int,
    max_bytes: int,
    timeout_sec: int,
    memory_bytes: int,
    allow_unprivileged: bool,
) -> tuple[dict[str, bytes] | None, str]:
    """Export the method for one game inside the sandbox.

    Args:
        document: The preset built by ``package_scan.read_preset``; the same for
            every game.
        env_id: The game's environment ID.
        n_seeds: Number of seeds the programs are batched over.
        total_steps: Run length compiled into the programs.
        max_bytes: Largest accepted total size of the exported files.
        timeout_sec: Wall-clock limit for the child.
        memory_bytes: Address-space limit for the child.
        allow_unprivileged: See ``identity``.

    Returns:
        ``(files, "")`` with the content of the five programs and the manifest on
        success, or ``(None, reason)`` when the submission failed to build.

    Raises:
        EvaluationError: The sandbox itself could not be set up.
    """
    who = identity(SANDBOX_USER, allow_unprivileged)
    workdir = Path(tempfile.mkdtemp(prefix="build-"))
    try:
        out = workdir / "out"
        out.mkdir()
        workdir.chmod(0o700)
        if who is not None:
            os.chown(workdir, *who)
            os.chown(out, *who)
        job = {
            "document": document,
            "env_id": env_id,
            "n_seeds": n_seeds,
            "total_steps": total_steps,
            "work": str(workdir),
            "out": str(out),
        }
        environment = {
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "HOME": str(workdir),
            "TMPDIR": str(workdir),
            "MPLCONFIGDIR": str(workdir),
            "JAX_PLATFORMS": "cpu",
            "OMP_NUM_THREADS": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        process = subprocess.Popen(
            [
                sys.executable,
                "-I",
                "-X",
                f"pycache_prefix={workdir / 'pycache'}",
                "-c",
                JOB,
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            cwd=workdir,
            env=environment,
            preexec_fn=_demote(  # noqa: PLW1509 - the hook only calls async-signal-safe system calls
                who, CPU_SECONDS_PER_SECOND * timeout_sec, memory_bytes
            ),
        )
        try:
            _, stderr = process.communicate(json.dumps(job).encode(), timeout_sec)
        except subprocess.TimeoutExpired:
            _kill_group(process)
            return None, f"building the method took longer than {timeout_sec} seconds"
        finally:
            _kill_group(process)
        if process.returncode != 0:
            lines = stderr.decode(errors="replace").strip().splitlines()
            tail = lines[-1][:400] if lines else "no error output"
            return None, f"building the method failed: {tail}"
        try:
            files, total = {}, 0
            for name in PROGRAM_FILES:
                files[name] = _read(out / name, MAX_FILE_BYTES)
                total += len(files[name])
            extra = sorted(set(os.listdir(out)) - set(PROGRAM_FILES))
        except (OSError, ValueError) as error:
            return None, f"building the method produced unusable programs: {error}"
        if extra:
            return None, f"the export wrote unexpected files: {extra[:5]}"
        if total > max_bytes:
            return (
                None,
                f"the exported programs hold {total} bytes, more than the allowed {max_bytes}",
            )
        return files, ""
    finally:
        _remove(workdir, who)


def _kill_group(process: subprocess.Popen) -> None:
    """Kill everything left in the child's session and reap the child."""
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass
    try:
        process.wait(10)
    except subprocess.TimeoutExpired:
        pass


def _remove(workdir: Path, who: tuple[int, int] | None) -> None:
    """Delete a scratch directory the sandbox user may have filled with odd modes."""
    shutil.rmtree(workdir, ignore_errors=True)
    if workdir.exists() and who is not None:
        subprocess.run(["/bin/chmod", "-R", "u+rwX", str(workdir)], check=False)
        shutil.rmtree(workdir, ignore_errors=True)
