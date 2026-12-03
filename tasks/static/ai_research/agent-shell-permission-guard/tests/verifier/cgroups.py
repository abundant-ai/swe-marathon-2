"""Kernel-enforced aggregate budgets inside an already delegated cgroup subtree."""

import os
import stat
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from .contracts import EvaluationError

MEMORY_BYTES = 2_000_000_000
TASKS = 64


def control_read(path: Path) -> str:
    """Read a small cgroup control file without following a substituted link."""
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    with os.fdopen(descriptor, "r", encoding="ascii") as stream:
        value = stream.read(65537)
    if len(value) > 65536:
        raise EvaluationError("Oversized cgroup control value")
    return value.strip()


def control_write(path: Path, value: str) -> None:
    """Change only a caller-owned cgroup control, never an ancestor or host setting."""
    descriptor = os.open(path, os.O_WRONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        payload = (value + "\n").encode("ascii")
        if os.write(descriptor, payload) != len(payload):
            raise EvaluationError("Incomplete cgroup control write")
    finally:
        os.close(descriptor)


def mountinfo_lines() -> Iterator[str]:
    """Read only this process's mount metadata with explicit byte/work bounds."""
    with Path("/proc/self/mountinfo").open("rb") as stream:
        for _ in range(4096):
            raw = stream.readline(8193)
            if not raw:
                return
            if len(raw) > 8192:
                raise EvaluationError(
                    "A mount metadata line exceeds its observation bound"
                )
            try:
                yield raw.decode("utf-8")
            except UnicodeError as error:
                raise EvaluationError("Mount metadata is not valid UTF-8") from error
        if stream.read(1):
            raise EvaluationError("Mount metadata exceeds its observation count bound")


def current_cgroup() -> tuple[Path, Path]:
    """Locate only the controller's current cgroup, never an arbitrary ancestor.

    The second result is its visible cgroup2 mount root. Discovery confers no
    delegation: ensure_delegated still rejects a populated or read-only leaf.
    A usable empty parent must otherwise come from trusted, reviewed platform
    configuration baked into the verifier image.
    """
    memberships = [
        line[3:]
        for line in control_read(Path("/proc/self/cgroup")).splitlines()
        if line.startswith("0::")
    ]
    if len(memberships) != 1:
        raise EvaluationError("Unified cgroup membership cannot be established")
    membership = Path(memberships[0])
    candidates = []
    for line in mountinfo_lines():
        left, right = line.split(" - ", 1)
        if right.split()[0] != "cgroup2":
            continue
        fields = left.split()
        mount_root, mountpoint = (
            Path(
                fields[index]
                .replace("\\040", " ")
                .replace("\\011", "\t")
                .replace("\\012", "\n")
                .replace("\\134", "\\")
            )
            for index in (3, 4)
        )
        try:
            relative = membership.relative_to(mount_root)
        except ValueError:
            continue
        candidate = mountpoint / relative
        if (
            candidate.is_dir()
            and str(os.getpid()) in control_read(candidate / "cgroup.procs").split()
        ):
            candidates.append((candidate, mountpoint))
    if len(candidates) != 1:
        raise EvaluationError("Current task cgroup has no unique visible mapping")
    return candidates[0]


def check_cpu_quota(workers: int) -> None:
    """Read inherited quotas within the visible mount, never selecting a writable parent."""
    current, mountpoint = current_cgroup()
    while True:
        quota = current / "cpu.max"
        if quota.exists():
            value, period = control_read(quota).split()
            if value != "max" and int(value) < workers * int(period):
                raise EvaluationError(
                    "Visible CPU quota is below the verifier worker allocation"
                )
        if current == mountpoint:
            break
        current = current.parent


def ensure_delegated(root: Path) -> None:
    """Require a pre-existing root-owned cgroup2 delegation with enabled controllers.

    This never mounts cgroups, enables host delegation, moves the controller,
    or changes any control in the supplied delegation root. The launcher must
    provide this prerequisite before starting the separate verifier.
    """
    if not root.is_absolute() or root.resolve(strict=True) != root:
        raise EvaluationError("The delegated cgroup path is not canonical")
    information = root.lstat()
    if (
        not stat.S_ISDIR(information.st_mode)
        or information.st_uid != 0
        or information.st_mode & 0o022
    ):
        raise EvaluationError("The delegated cgroup root is not protected")
    mounts: list[tuple[int, str]] = []
    for line in mountinfo_lines():
        left, right = line.split(" - ", 1)
        raw = left.split()[4]
        for encoded, decoded in (
            ("\\040", " "),
            ("\\011", "\t"),
            ("\\012", "\n"),
            ("\\134", "\\"),
        ):
            raw = raw.replace(encoded, decoded)
        mountpoint = Path(raw)
        if mountpoint == root or mountpoint in root.parents:
            mounts.append((len(mountpoint.parts), right.split()[0]))
    if not mounts or max(mounts)[1] != "cgroup2":
        raise EvaluationError("The supplied delegation is not a cgroup v2 filesystem")
    if control_read(root / "cgroup.type") != "domain":
        raise EvaluationError("The supplied cgroup delegation is not a domain")
    for name in ("cgroup.controllers", "cgroup.subtree_control"):
        if not {"memory", "pids"} <= set(control_read(root / name).split()):
            raise EvaluationError(
                "Memory and task controllers were not delegated and enabled"
            )
    if control_read(root / "cgroup.procs"):
        raise EvaluationError(
            "No empty delegated parent is available; the verifier will not migrate existing tasks"
        )


def kill_owned(path: Path) -> None:
    """Stop every task in this owned subtree and wait for kernel population accounting."""
    control_write(path / "cgroup.kill", "1")
    deadline = time.monotonic() + 5
    while True:
        values = dict(
            line.split() for line in control_read(path / "cgroup.events").splitlines()
        )
        if values.get("populated") == "0":
            return
        if time.monotonic() >= deadline:
            raise EvaluationError("An owned candidate cgroup did not become empty")
        time.sleep(0.01)


@contextmanager
def owned_cgroup_root(delegated: Path | None) -> Iterator[Path]:
    """Create and clean only this evaluation's child within existing delegation.

    The root controller remains outside the child. Controller enablement below
    it is confined to a directory created exclusively by this invocation.
    """
    owned: Path | None = None
    try:
        if delegated is None:
            delegated, _ = current_cgroup()
        ensure_delegated(delegated)
        owned = delegated / ("guard-eval-" + uuid.uuid4().hex)
        owned.mkdir(mode=0o700)
        if control_read(owned / "cgroup.procs"):
            raise EvaluationError(
                "New evaluation cgroup unexpectedly contains processes"
            )
        control_write(owned / "cgroup.subtree_control", "+memory +pids")
        if not {"memory", "pids"} <= set(
            control_read(owned / "cgroup.subtree_control").split()
        ):
            raise EvaluationError("Owned cgroup controllers could not be enabled")
        yield owned
    except OSError as error:
        raise EvaluationError(
            "Required writable cgroup v2 delegation is unavailable"
        ) from error
    finally:
        if owned is not None and owned.exists():
            kill_owned(owned)
            for child in owned.iterdir():
                if child.is_dir():
                    child.rmdir()
            owned.rmdir()


class CandidateCgroup:
    """One aggregate 2 GB, zero-swap, 64-task kernel budget for a build or session."""

    def __init__(self, root: Path) -> None:
        """Prepare a fresh empty budget and expose only its attach descriptor."""
        self.path = root / ("candidate-" + uuid.uuid4().hex)
        self.closed = False
        self.join_fd = -1
        try:
            self.path.mkdir(mode=0o700)
            settings = {
                "memory.max": str(MEMORY_BYTES),
                "memory.swap.max": "0",
                "memory.oom.group": "1",
                "pids.max": str(TASKS),
            }
            for name, value in settings.items():
                control_write(self.path / name, value)
                if control_read(self.path / name) != value:
                    raise EvaluationError(
                        "A candidate kernel limit did not take effect"
                    )
            if control_read(self.path / "cgroup.procs"):
                raise EvaluationError("New candidate cgroup is populated")
            self.join_fd = os.open(
                self.path / "cgroup.procs", os.O_WRONLY | os.O_NOFOLLOW | os.O_CLOEXEC
            )
        except (OSError, EvaluationError) as error:
            self.close()
            raise EvaluationError(
                "Candidate aggregate budget cannot be established"
            ) from error

    def release_descriptor(self) -> None:
        """Close the controller's copy once the trusted native child inherits it."""
        if self.join_fd >= 0:
            os.close(self.join_fd)
            self.join_fd = -1

    def close(self) -> None:
        """Kill and remove only this invocation's candidate group."""
        if self.closed:
            return
        self.release_descriptor()
        if self.path.exists():
            kill_owned(self.path)
            self.path.rmdir()
        self.closed = True
