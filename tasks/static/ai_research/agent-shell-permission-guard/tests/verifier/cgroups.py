"""Kernel-enforced aggregate budgets inside an already delegated cgroup subtree."""

import os
import stat
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from .contracts import EvaluationError

MEMORY_BYTES = 2_000_000_000
TASKS = 64


@dataclass(frozen=True)
class VisibleMount:
    """A visible filesystem view with its device identity and internal root."""

    point: Path
    root: Path
    filesystem: str
    device: tuple[int, int]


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


def current_cgroup(mounts: tuple[str, ...] | None = None) -> tuple[Path, Path]:
    """Locate only the controller's current cgroup, never an arbitrary ancestor.

    The second result is its visible cgroup2 mount root. Discovery confers no
    delegation: ensure_delegated still rejects a populated or read-only leaf.
    A usable empty parent must otherwise come from trusted, reviewed platform
    configuration baked into the verifier image.

    Args:
        mounts: Optional bounded mount-table snapshot shared with quota checks.
            Other callers read the current mount table when this is omitted.

    Returns:
        The controller's cgroup directory and its visible cgroup2 mount point.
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
    for line in mountinfo_lines() if mounts is None else mounts:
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


def visible_cgroup_mount(path: Path, mounts: tuple[str, ...]) -> Path:
    """Resolve the most specific visible mount covering a cgroup path.

    Called by check_cpu_quota with one bounded mount-table snapshot. Considering
    every filesystem type prevents an overmount from being mistaken for the
    cgroup filesystem beneath it. A same-filesystem view rooted above the selected
    root exposes additional ancestry that a local walk cannot establish, so that
    topology is unsupported. Equal-root views add no ancestors. This function
    performs no I/O and does not traverse an alternate mount.

    Args:
        path: Canonical absolute directory whose visible ancestry will be read.
        mounts: Complete bounded lines from this process's mountinfo file.

    Returns:
        The unique covering cgroup2 mount point at which traversal must stop.

    Raises:
        EvaluationError: Metadata is malformed, ambiguous, maps another filesystem,
            or exposes unsupported ancestry through another view of that filesystem.
    """
    records: list[VisibleMount] = []
    for line in mounts:
        try:
            left, right = line.split(" - ", 1)
            fields, filesystem = left.split(), right.split()
            if len(fields) < 6 or len(filesystem) < 3:
                raise ValueError("Incomplete mount metadata")
            device_fields = fields[2].split(":")
            if len(device_fields) != 2 or any(
                not field.isascii() or not field.isdecimal() for field in device_fields
            ):
                raise ValueError("Malformed mount device identity")
            device = (int(device_fields[0]), int(device_fields[1]))
            paths = []
            for raw in fields[3:5]:
                for encoded, decoded in (
                    ("\\040", " "),
                    ("\\011", "\t"),
                    ("\\012", "\n"),
                    ("\\134", "\\"),
                ):
                    raw = raw.replace(encoded, decoded)
                parsed = Path(raw)
                if (
                    not parsed.is_absolute()
                    or ".." in parsed.parts
                    or str(parsed) != raw
                    or raw.startswith("//")
                    or "\x00" in raw
                ):
                    raise ValueError("Noncanonical mount path")
                paths.append(parsed)
            records.append(VisibleMount(paths[1], paths[0], filesystem[0], device))
        except ValueError as error:
            raise EvaluationError("Malformed visible mount metadata") from error
    candidates = [
        record
        for record in records
        if path == record.point or record.point in path.parents
    ]
    if not candidates:
        raise EvaluationError("CPU quota path has no visible mount mapping")
    depth = max(len(record.point.parts) for record in candidates)
    nearest = [record for record in candidates if len(record.point.parts) == depth]
    if len(nearest) != 1 or nearest[0].filesystem != "cgroup2":
        raise EvaluationError("CPU quota path has no unique covering cgroup2 mount")
    selected = nearest[0]
    if any(
        record is not selected
        and record.filesystem == "cgroup2"
        and record.device == selected.device
        and record.root in selected.root.parents
        for record in records
    ):
        raise EvaluationError(
            "CPU quota ancestry has an unsupported visible ancestor mount"
        )
    return selected.point


def check_inherited_cpu_quota(path: Path, mountpoint: Path, workers: int) -> None:
    """Reject a visible inherited bandwidth limit below the required worker count.

    check_cpu_quota supplies the canonical path and its resolved mount boundary.
    No control files are written. Absent cpu.max files retain their existing
    treatment and are not evidence of an unlimited or idle CPU allocation.

    Args:
        path: The controller or candidate delegation directory to start from.
        mountpoint: Its covering cgroup2 mount, included in the inspected ancestry.
        workers: Positive number of CPU equivalents required by the verifier.

    Raises:
        EvaluationError: A visible limit is insufficient, malformed or unreadable,
            or the observed directory hierarchy no longer matches the mapping.
    """
    if path != mountpoint and mountpoint not in path.parents:
        raise EvaluationError("CPU quota path is outside its visible mount")
    current = path
    while True:
        if not current.is_dir():
            raise EvaluationError("CPU quota ancestry contains a missing directory")
        try:
            fields = control_read(current / "cpu.max").split()
        except FileNotFoundError:
            fields = None
        if fields is not None:
            if (
                len(fields) != 2
                or not fields[1].isascii()
                or not fields[1].isdecimal()
                or int(fields[1]) <= 0
                or (
                    fields[0] != "max"
                    and (
                        not fields[0].isascii()
                        or not fields[0].isdecimal()
                        or int(fields[0]) <= 0
                    )
                )
            ):
                raise EvaluationError("Malformed inherited cpu.max value")
            value, period = fields
            if value != "max" and int(value) < workers * int(period):
                raise EvaluationError(
                    "Visible CPU quota is below the verifier worker allocation"
                )
        if current == mountpoint:
            break
        current = current.parent


def check_cpu_quota(workers: int, candidate_root: Path | None) -> None:
    """Check visible CPU bandwidth on both controller and candidate ancestries.

    verify calls this with its actual owned candidate delegation before any
    candidate is launched. Each path stops at its own visible cgroup2 mount.
    Hidden ancestors, missing CPU interfaces, scheduling contention and CPU
    idleness remain unobserved; this check never grants or modifies resources.

    Args:
        workers: Positive number of CPU equivalents required by the verifier.
        candidate_root: The owned cgroup root used to create candidate children.

    Raises:
        EvaluationError: Either visible ancestry is insufficient, malformed,
            unreadable or lacks an unambiguous cgroup2 mapping.
    """
    try:
        if workers <= 0 or candidate_root is None:
            raise EvaluationError("CPU quota check has no valid candidate allocation")
        mounts = tuple(mountinfo_lines())
        controller, controller_mount = current_cgroup(mounts)
        for path in (controller, candidate_root):
            if not path.is_absolute() or path.resolve(strict=True) != path:
                raise EvaluationError("CPU quota path is not canonical")
            mountpoint = visible_cgroup_mount(path, mounts)
            if path == controller and mountpoint != controller_mount:
                raise EvaluationError(
                    "Controller cgroup mapping disagrees with mount metadata"
                )
            check_inherited_cpu_quota(path, mountpoint, workers)
    except (OSError, ValueError, IndexError) as error:
        raise EvaluationError(
            "Inherited CPU quotas cannot be observed intact"
        ) from error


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
