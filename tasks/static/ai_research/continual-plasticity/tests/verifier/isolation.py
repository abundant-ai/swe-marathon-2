"""Separation between the grader and the learner process.

Pure functions build the command prefix and the environment that put the
learner process under another user. Adapters close directories, probe that the
separation holds, and remove whatever a learner process leaves behind.
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import time
from collections.abc import Mapping, Sequence
from pathlib import Path

from verifier.contracts import EvaluationError

SYSTEM_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
FORWARDED_VARIABLES = ("LD_LIBRARY_PATH", "NVIDIA_VISIBLE_DEVICES")

# Raise the learner's out-of-memory score so that, when memory runs out, the
# kernel stops the learner process and not the trusted one beside it.
_OOM_PREFIX = (
    "/bin/sh",
    "-c",
    'echo 1000 > /proc/self/oom_score_adj 2>/dev/null; exec "$@"',
    "sh",
)

_PROBE = r"""
import json, os, sys
reached = []
for path in sys.argv[1:]:
    try:
        if os.path.isdir(path):
            os.listdir(path)
        else:
            with open(path, "rb") as handle:
                handle.read(1)
        reached.append(path)
        continue
    except OSError:
        pass
    try:
        target = os.path.join(path, ".probe") if os.path.isdir(path) else path
        with open(target, "ab"):
            pass
        reached.append(path)
    except OSError:
        pass
print(json.dumps({"uid": os.getuid(), "euid": os.geteuid(), "reached": reached}))
"""

_KILL_ALL = (
    "import os, signal, sys\n"
    "uid = int(sys.argv[1])\n"
    "assert uid != 0 and os.getuid() == uid and os.geteuid() == uid\n"
    "os.kill(-1, signal.SIGKILL)\n"
)


def device_binding(device: str) -> tuple[str | None, str]:
    """Translate a configured device into visibility and an in-process name.

    Every accelerator seed sees exactly one device, named ``cuda:0`` inside
    both the trusted seed process and the learner process, so the device name
    tells a learner nothing about which seed or slot it is running in.

    Args:
        device: ``cpu``, ``cuda`` or ``cuda:<index>`` from the configuration.

    Returns:
        The value for ``CUDA_VISIBLE_DEVICES`` (``None`` leaves it unset) and
        the device string to pass to the harness.

    Raises:
        EvaluationError: The string is none of the accepted forms.
    """
    if device == "cpu":
        return "", "cpu"
    if device == "cuda":
        return None, "cuda"
    prefix, _, index = device.partition(":")
    if prefix == "cuda" and index.isdigit():
        return index, "cuda:0"
    raise EvaluationError(f"config.json: unsupported device {device!r}")


def learner_command_prefix(uid: int | None, namespaces: bool) -> tuple[str, ...]:
    """Build the arguments placed before the learner process's Python command.

    Passed to the harness as ``LearnerProcess.command_prefix``.

    Args:
        uid: Uid and gid to run under, or ``None`` to keep the caller's user
            (author checks without root).
        namespaces: Also give the process its own network and IPC namespaces,
            which removes loopback sockets and shared memory as channels
            between learner processes. Only valid with a uid.

    Returns:
        The prefix; empty when ``uid`` is ``None``.
    """
    if uid is None:
        return ()
    drop = (
        "setpriv",
        f"--reuid={uid}",
        f"--regid={uid}",
        "--clear-groups",
        "--no-new-privs",
        "--inh-caps=-all",
        "--bounding-set=-all",
    )
    unshare = ("unshare", "--net", "--ipc", "--") if namespaces else ()
    return (*_OOM_PREFIX, *unshare, *drop)


def learner_environment(
    home: Path, visible_devices: str | None, inherited: Mapping[str, str], python: Path
) -> dict[str, str]:
    """Build the complete environment of the learner process.

    Nothing of the grader's environment reaches the learner except the two
    loader variables the GPU runtime needs.

    Args:
        home: The run's scratch directory, owned by the learner user; used as
            home, temporary directory and compilation cache.
        visible_devices: Value for ``CUDA_VISIBLE_DEVICES``; ``None`` leaves
            it unset.
        inherited: The grader's environment, from which only
            ``FORWARDED_VARIABLES`` are copied.
        python: The interpreter; its directory goes first on ``PATH``.

    Returns:
        A new mapping.
    """
    environment = {
        "PATH": f"{python.parent}:/usr/local/nvidia/bin:/usr/local/cuda/bin:{SYSTEM_PATH}",
        "HOME": str(home),
        "TMPDIR": str(home),
        "USER": "learner",
        "LOGNAME": "learner",
        "LANG": "C.UTF-8",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONUNBUFFERED": "1",
        "TORCHINDUCTOR_CACHE_DIR": str(home / "inductor"),
        "TRITON_CACHE_DIR": str(home / "triton"),
    }
    if visible_devices is not None:
        environment["CUDA_VISIBLE_DEVICES"] = visible_devices
    for name in FORWARDED_VARIABLES:
        if name in inherited:
            environment[name] = inherited[name]
    return environment


def trusted_environment(
    visible_devices: str | None, inherited: Mapping[str, str]
) -> dict[str, str]:
    """Build the environment of a trusted seed process.

    Args:
        visible_devices: Value for ``CUDA_VISIBLE_DEVICES``; ``None`` leaves
            it unset.
        inherited: The grader's environment; only the GPU loader variables
            are copied.

    Returns:
        A new mapping with a system-only ``PATH``.
    """
    environment = {
        "PATH": f"/usr/local/nvidia/bin:/usr/local/cuda/bin:{SYSTEM_PATH}",
        "HOME": "/root",
        "LANG": "C.UTF-8",
    }
    if visible_devices is not None:
        environment["CUDA_VISIBLE_DEVICES"] = visible_devices
    for name in FORWARDED_VARIABLES:
        if name in inherited:
            environment[name] = inherited[name]
    return environment


def seal_directories(paths: Sequence[Path]) -> None:
    """Make directories readable by root only.

    Called by ``verify`` before any learner process exists, for the grader's
    own directory, the delivered ``/app`` and the output directory.

    Args:
        paths: Existing directories. Each is given to root with mode 0700;
            nothing below it is touched, because a closed directory hides it.

    Raises:
        EvaluationError: A directory is missing or cannot be changed.
    """
    for path in paths:
        try:
            os.chown(path, 0, 0)
            os.chmod(path, 0o700)
        except OSError as error:
            raise EvaluationError(f"cannot close {path}: {error}") from error


def close_shared_directories(paths: Sequence[Path]) -> None:
    """Remove other users' write permission from shared scratch directories.

    Without a place every user can write, one learner process cannot leave
    files for the learner process of a later or concurrent seed.

    Args:
        paths: Directories such as ``/tmp`` and ``/dev/shm``. Missing ones
            are skipped.

    Raises:
        EvaluationError: A directory exists but cannot be changed.
    """
    for path in paths:
        try:
            mode = stat.S_IMODE(os.stat(path).st_mode)
            os.chmod(path, mode & ~0o002)
        except FileNotFoundError:
            continue
        except OSError as error:
            raise EvaluationError(f"cannot close {path}: {error}") from error


def namespaces_available() -> bool:
    """Report whether this container lets root create network and IPC namespaces.

    Returns:
        True when ``unshare --net --ipc`` runs a trivial command.
    """
    if shutil.which("unshare") is None:
        return False
    try:
        probe = subprocess.run(
            ["unshare", "--net", "--ipc", "--", "true"],
            capture_output=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return probe.returncode == 0


def probe_access(
    prefix: Sequence[str],
    environment: Mapping[str, str],
    cwd: Path,
    python: Path,
    uid: int,
    protected: Sequence[Path],
) -> None:
    """Check that the learner's user cannot read or write the protected paths.

    Runs a tiny script under exactly the prefix and environment the learner
    process will get. Called once per device slot before any submitted code.

    Args:
        prefix: The learner's command prefix.
        environment: The learner's environment.
        cwd: The learner's working directory.
        python: Interpreter to run the probe with.
        uid: Uid the probe must report.
        protected: Files and directories that must be out of reach.

    Raises:
        EvaluationError: The probe did not run, ran under another uid, or
            reached a protected path.
    """
    try:
        probe = subprocess.run(
            [*prefix, str(python), "-I", "-c", _PROBE, *map(str, protected)],
            capture_output=True,
            env=dict(environment),
            cwd=cwd,
            timeout=120,
            check=False,
            text=True,
        )
        report = json.loads(probe.stdout)
    except (OSError, subprocess.SubprocessError, ValueError) as error:
        raise EvaluationError(f"isolation probe did not run: {error}") from error
    if report.get("uid") != uid or report.get("euid") != uid:
        raise EvaluationError(f"isolation probe ran as uid {report.get('uid')}")
    if report.get("reached"):
        raise EvaluationError(
            f"the learner user can reach {', '.join(report['reached'])}"
        )


def _owned_processes(uid: int) -> list[int]:
    """List the processes owned by a user.

    Args:
        uid: Real uid to look for.

    Returns:
        Process ids whose ``/proc`` entry belongs to ``uid``. Zombies are
        left out: they hold no memory, files or code, and only their parent
        can remove them.
    """
    found: list[int] = []
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        try:
            if os.stat(f"/proc/{name}").st_uid != uid:
                continue
            status = Path(f"/proc/{name}/stat").read_text(errors="replace")
        except OSError:
            continue
        if status.rpartition(")")[2].split()[:1] != ["Z"]:
            found.append(int(name))
    return found


def kill_owned_processes(uid: int, python: Path) -> None:
    """Stop every process of a learner user.

    Called after each seed, because a learner can start processes that leave
    the session's process group. A helper running as that user signals all of
    its processes at once, then ``/proc`` is rescanned until none remain.

    Args:
        uid: The learner user's uid; never zero and never the caller's own.
        python: Interpreter for the helper.

    Raises:
        EvaluationError: ``uid`` is not a separate user, or processes of the
            user survive repeated attempts.
    """
    if uid == 0 or uid == os.getuid():
        raise EvaluationError("refusing to sweep the grader's own user")
    for _ in range(20):
        if not _owned_processes(uid):
            return
        try:
            subprocess.run(
                [str(python), "-I", "-c", _KILL_ALL, str(uid)],
                user=uid,
                group=uid,
                extra_groups=[],
                cwd="/",
                env={},
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=60,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            pass
        for pid in _owned_processes(uid):
            try:
                os.kill(pid, 9)
            except OSError:
                pass
        time.sleep(0.1)
    if _owned_processes(uid):
        raise EvaluationError(f"processes of uid {uid} could not be stopped")


def remove_owned_ipc(uid: int) -> None:
    """Remove System V shared memory, queues and semaphores owned by a user.

    Best effort, after the user's processes are gone: these objects outlive
    processes and could carry data from one seed to the next.

    Args:
        uid: The learner user's uid.
    """
    for table, option in (("shm", "-m"), ("msg", "-q"), ("sem", "-s")):
        try:
            lines = Path(f"/proc/sysvipc/{table}").read_text().splitlines()
        except OSError:
            continue
        if not lines or "uid" not in lines[0].split():
            continue
        column = lines[0].split().index("uid")
        for line in lines[1:]:
            fields = line.split()
            if len(fields) > column and fields[column] == str(uid):
                subprocess.run(
                    ["ipcrm", option, fields[1]], capture_output=True, check=False
                )


def clean_after_learner(uid: int | None, scratch: Path, python: Path) -> None:
    """Remove everything one learner process could leave behind.

    Called after every seed and after the preflight run.

    Args:
        uid: The learner user's uid, or ``None`` when privileges are not
            dropped; then only the scratch directory is removed.
        scratch: The learner process's working directory.
        python: Interpreter for the process sweep.

    Raises:
        EvaluationError: Processes of the user could not be stopped.
    """
    if uid is not None:
        kill_owned_processes(uid, python)
        remove_owned_ipc(uid)
    shutil.rmtree(scratch, ignore_errors=True)
