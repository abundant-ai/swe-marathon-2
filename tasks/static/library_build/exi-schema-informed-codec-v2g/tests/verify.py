"""Grades the codec at /app/exi on the private cases baked into this image.

Each case runs in its own process as an unprivileged user (one per lane), in a fresh directory
holding only that case's inputs, with no network, a 1.5 GiB address-space limit, a thread limit, a
file-size limit and a time limit. The whole process group, and every other process of the lane's
user, is ended when the run ends or reaches its limit; a run that reaches its limit has no output.
Outputs are compared with the expected results recorded for the case: encoded bits event by event
(or, for pre-compression and compression, channel by channel and stream by stream), decoded events
object by object, and strict-mode error reports by kind and event. The reward is the weighted mean
of the family scores.

What the delivered codec or its tree causes scores 0 for the cases it touches. A fault of the
checking machine itself (a run user missing, the delivery record missing, the case files not
matching their fixed counts) publishes no reward: the process exits with status 2.
"""

import base64
import ctypes
import errno
import hashlib
import io
import json
import os
import pwd
import re
import resource
import select
import shutil
import signal
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import zlib
from contextlib import ExitStack
from typing import Any

TESTS = "/tests"
CASES = os.path.join(TESTS, "cases")
ISO_DIR = "/opt/exi/iso15118-20"
APP = "/app"
EXI = os.path.join(APP, "exi")
LOGS = "/logs/verifier"
OUTPUT_NAMES = ("reward.txt", "reward.json", "metrics.json", "score_raw.json")
COLLECTED = "/var/lib/sysmaint/out"
MODES = os.path.join(COLLECTED, "modes.json")
RECORD = os.path.join(COLLECTED, "record.json")
RUNS = "/var/lib/exi-runs"
ROOM = "/var/lib/exi-check/room"
ROOM_BYTES = 64 << 20
PYTHON = "/usr/bin/python3"
RM = "/bin/rm"

RUN_USERS = ("exi1", "exi2", "exi3", "exi4")  # one user per lane
AS_LIMIT = 1536 << 20
FSIZE_LIMIT = 64 << 20
NPROC_LIMIT = 64
OUT_CAP = FSIZE_LIMIT
SCAN_CHUNK_BYTES = 1 << 20
DISK_FLOOR = 1 << 30  # observed shared-capacity exhaustion invalidates grading
MEMORY_MARGIN = 512 << 20
POLL = 0.25

# The check's own time: task.toml gives it 14,400 s. The scan of /app may use 1,200 s; no case
# starts unless it can reach its limit 900 s before the end, so the outputs are always written.
VERIFIER_SECONDS = 14400
SCAN_SECONDS = 1200
FINISH_SECONDS = 900
CASE_OVERHEAD = 20

FAMILIES = {
    "F0": 0.05,
    "F1": 0.10,
    "F2": 0.15,
    "F3": 0.35,
    "F4": 0.25,
    "F5": 0.05,
    "F6": 0.05,
}
COUNTS = {"F0": 80, "F1": 240, "F2": 300, "F3": 450, "F4": 300, "F5": 90, "F6": 60}
# A case with fewer events than this counts only when exact.
EXACT_BELOW = {"F2": 100, "F3": 100, "F4": 100}
EXACT_BELOW_DEFAULT = 40
# A case with at least this many events earns half of its partial credit.
REAL_SIZE = 2000

# Third-party EXI code: Java package declarations, class-file paths inside binaries, and the
# identifiers of generated and C EXI codecs on lines that are not comments.
JAVA_PACKAGE = re.compile(
    rb"(?m)^[ \t]*package[ \t]+(?:com\.siemens\.ct\.exi|org\.openexi|com\.sumerogi)\b"
)
CLASS_PATHS = (b"com/siemens/ct/exi/", b"org/openexi/", b"com/sumerogi/")
GENERATED = (
    b"cbv2g_",
    b"exi_bitstream_t",
    b"decode_iso20_exiDocument",
    b"encode_iso20_exiDocument",
    b"EXIPSchema",
)
GENERATED_LINES = 3
COMMENT_START = (b"//", b"#", b"*", b"/*", b"--", b";", b'"""', b"'''")
HEX_RUN = re.compile(rb"[0-9a-f]{12,}")

# Linux seccomp_data.arch and syscall numbers from the native UAPI tables.
AFFINITY_ABIS = {"x86_64": (0xC000003E, 203), "aarch64": (0xC00000B7, 122)}
# Native clone, fork, vfork, clone3 syscall numbers; arm64 has no fork/vfork syscall.
PROCESS_ABIS = {"x86_64": (56, 57, 58, 435), "aarch64": (220, None, None, 435)}
THREAD_FLAGS = 0x00000100 | 0x00010000  # CLONE_VM | CLONE_THREAD
READY = b"ready\n"
SETUP_SECONDS = 10


def affinity_filter(machine: str) -> list[tuple[int, int, int, int]]:
    """Build the launcher's native CPU and single-address-space seccomp policy.

    Args:
        machine: Linux uname architecture, x86_64 or aarch64.

    Returns:
        New classic-BPF instructions. Native threads must share VM and thread
        group; clone3 returns ENOSYS for libc's legacy-clone fallback. Alternate
        ABIs, x32 calls and later affinity changes remain refused.

    Raises:
        KeyError: The architecture has no reviewed syscall table.
    """
    arch, syscall = AFFINITY_ABIS[machine]
    clone, fork, vfork, clone3 = PROCESS_ABIS[machine]
    denied = 0x00050000 | errno.EPERM
    program = [
        (0x20, 0, 0, 4),  # LD W ABS seccomp_data.arch
        (0x15, 1, 0, arch),  # JEQ
        (0x06, 0, 0, 0x80000000),  # RET KILL_PROCESS
        (0x20, 0, 0, 0),  # LD W ABS seccomp_data.nr
        (0x45, 0, 1, 0x40000000),  # JSET __X32_SYSCALL_BIT
        (0x06, 0, 0, denied),
        (0x15, 0, 1, syscall),  # JEQ sched_setaffinity
        (0x06, 0, 0, denied),
        (0x15, 0, 1, clone3),
        (0x06, 0, 0, 0x00050000 | errno.ENOSYS),
    ]
    for number in (fork, vfork):
        if number is not None:
            program.extend([(0x15, 0, 1, number), (0x06, 0, 0, denied)])
    program.extend(
        [
            (0x15, 0, 4, clone),
            (0x20, 0, 0, 16),  # LD W ABS low word of seccomp_data.args[0]
            (0x54, 0, 0, THREAD_FLAGS),  # AND K
            (0x15, 1, 0, THREAD_FLAGS),
            (0x06, 0, 0, denied),
            (0x06, 0, 0, 0x7FFF0000),  # RET ALLOW
        ]
    )
    return program


def pin_cpu(cpu: int) -> None:
    """Pin the dropped launcher and install the inherited runtime restrictions.

    Args:
        cpu: One CPU permitted by the trusted parent's affinity mask.

    Raises:
        GradingError: Affinity readback does not match the chosen CPU.
        OSError: Linux cannot establish no-new-privileges or seccomp.
        KeyError: This CPU architecture has no reviewed filter.
    """

    class Filter(ctypes.Structure):
        _fields_ = [
            ("code", ctypes.c_ushort),
            ("jt", ctypes.c_ubyte),
            ("jf", ctypes.c_ubyte),
            ("k", ctypes.c_uint32),
        ]

    class Program(ctypes.Structure):
        _fields_ = [("len", ctypes.c_ushort), ("filter", ctypes.POINTER(Filter))]

    os.sched_setaffinity(0, {cpu})
    if os.sched_getaffinity(0) != {cpu}:
        raise GradingError("could not pin the codec to one CPU")
    ops = affinity_filter(os.uname().machine)
    filters = (Filter * len(ops))(*(Filter(*op) for op in ops))
    prog = Program(len(ops), filters)
    libc = ctypes.CDLL(None, use_errno=True)
    if (
        libc.prctl(38, 1, 0, 0, 0) != 0
        or libc.prctl(22, 2, ctypes.byref(prog), 0, 0) != 0
    ):
        raise OSError(ctypes.get_errno(), "could not protect codec runtime")


def launch_codec(args: list[str]) -> int:
    """Set lane bounds, drop credentials, publish readiness and replace with codec.

    Args:
        args: UID, GID, CPU, readiness FD, trusted-error FD, then codec arguments.
            The trusted parent owns both pipe descriptors and the work directory.

    Returns:
        126 for a confirmed invalid/unexecutable delivery; successful exec does
        not return. Required setup or unexpected OS errors propagate instead.

    Raises:
        GradingError: Setup or the readiness write cannot be established.
        OSError: A required limit, credential, filter or trusted exec operation fails.
    """
    uid, gid, cpu, receipt, exec_error = map(int, args[:5])
    os.set_inheritable(exec_error, False)
    for res, limit in (
        (resource.RLIMIT_AS, AS_LIMIT),
        (resource.RLIMIT_FSIZE, FSIZE_LIMIT),
        (resource.RLIMIT_NPROC, NPROC_LIMIT),
        (resource.RLIMIT_CORE, 0),
    ):
        resource.setrlimit(res, (limit, limit))
    with open("/proc/self/oom_score_adj", "w") as f:
        f.write("1000")
    os.setgroups([])
    os.setgid(gid)
    os.setuid(uid)
    pin_cpu(cpu)
    message = READY + struct.pack("!Q", time.monotonic_ns())
    if os.write(receipt, message) != len(message):
        raise GradingError("incomplete launch receipt")
    os.close(receipt)
    try:
        os.execv(EXI, [EXI, *args[5:]])
    except OSError as exc:
        if exc.errno in (
            errno.ENOENT,
            errno.EACCES,
            errno.ENOEXEC,
            errno.ENOTDIR,
            errno.ELOOP,
            errno.ETXTBSY,
            errno.ENAMETOOLONG,
        ):
            return 126
        # Reserve setup and OS resource failures for the trusted parent. A
        # candidate may choose any exit code, so communicate failures via a
        # close-on-exec descriptor rather than a reserved exit status.
        os.write(exec_error, b"!")
        raise


class GradingError(Exception):
    """A fault of the checking machine, not of the submission: no reward is published."""


# ---------------------------------------------------------------------------------------------
# The checker's own safety


def protect_self() -> int | None:
    """Observe the checker's OOM preference without requesting extra capability.

    Returns:
        Current Linux oom_score_adj, or None when it cannot be observed. The
        launcher initially sets each child to +1000, but without CAP_SYS_RESOURCE
        that value is not an immutable minimum. This is diagnostic, not proof
        that the checker survives OOM or that a child's kill is attributable.
    """
    try:
        with open("/proc/self/oom_score_adj", "r") as f:
            value = int(f.read(64).strip())
        return value if -1000 <= value <= 1000 else None
    except (OSError, ValueError):
        return None


def become_subreaper():
    """Adopt processes a run leaves behind, so they are reaped here and never count against the
    lane user's process limit as zombies."""
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        return libc.prctl(36, 1, 0, 0, 0) == 0
    except (OSError, AttributeError):
        return False


def reserve_room():
    """Set aside disk space so the outputs can be written however full the runs left the disk."""
    try:
        os.makedirs(os.path.dirname(ROOM), mode=0o700, exist_ok=True)
        fd = os.open(ROOM, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            os.posix_fallocate(fd, 0, ROOM_BYTES)
        finally:
            os.close(fd)
        return True
    except (OSError, AttributeError):
        return False


def give_back_room():
    try:
        os.unlink(ROOM)
    except OSError:
        pass


def close_dir(path):
    """Make a directory root's and writable by root alone, changing nothing else: no other user
    may then add, rename or remove entries in it."""
    try:
        st = os.lstat(path)
        if not stat.S_ISDIR(st.st_mode):
            return False
        if st.st_uid != 0:
            os.lchown(path, 0, -1)
        # group write is safe only for root's group, which no run user belongs to
        open_bits = st.st_mode & (0o002 | (0o020 if st.st_gid != 0 else 0))
        if open_bits:
            os.chmod(path, stat.S_IMODE(st.st_mode) & ~open_bits)
        return True
    except OSError:
        return False


def close_logs():
    """/logs and every folder in it: the runs may write in none of them."""
    top = os.path.dirname(LOGS)
    ok = close_dir(top)
    try:
        names = os.listdir(top)
    except OSError:
        return False
    for name in names:
        p = os.path.join(top, name)
        if os.path.isdir(p) and not os.path.islink(p):
            ok = close_dir(p) and ok
    return ok


class Outputs:
    """The output folder, opened once without following a link; every name is handled relative
    to that descriptor, and the outputs are created fresh, so nothing left under an output name
    (a file, a link, a folder) is read or followed."""

    def __init__(self, path):
        os.makedirs(path, exist_ok=True)
        self.path = path
        self.fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fchown(self.fd, 0, 0)
            os.fchmod(self.fd, 0o755)
            self.closed = True
        except OSError:
            self.closed = False
        self.remove(OUTPUT_NAMES)

    def same(self):
        try:
            here, there = os.fstat(self.fd), os.lstat(self.path)
        except OSError:
            return False
        return (here.st_dev, here.st_ino) == (there.st_dev, there.st_ino)

    def remove(self, names):
        for name in names:
            try:
                os.unlink(name, dir_fd=self.fd)
            except FileNotFoundError:
                pass
            except OSError as exc:
                if exc.errno not in (errno.EISDIR, errno.EPERM):
                    raise
                if not self.same() or not remove_tree(os.path.join(self.path, name)):
                    raise GradingError(f"cannot clear {self.path}/{name}") from exc

    def write(self, name, text):
        if not self.same():
            raise GradingError(
                f"{self.path} is no longer the folder opened at the start"
            )
        self.remove((name,))
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        with os.fdopen(os.open(name, flags, 0o644, dir_fd=self.fd), "w") as f:
            f.write(text)


def remove_tree(path, seconds=300):
    """Remove a file or a whole tree at any depth without following links; True when gone."""
    try:
        subprocess.run(
            [RM, "-rf", "--one-file-system", "--", path],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=seconds,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    try:
        os.lstat(path)
    except FileNotFoundError:
        return True
    return False


# ---------------------------------------------------------------------------------------------
# Processes


def process_uids(pid):
    """Real, effective, saved and filesystem UIDs, including for a dead group leader."""
    try:
        with open(f"/proc/{pid}/status", "rb") as f:
            for line in f:
                if line.startswith(b"Uid:"):
                    values = line.split()[1:]
                    if len(values) == 4 and all(v.isdigit() for v in values):
                        return tuple(map(int, values))
                    break
    except (FileNotFoundError, ProcessLookupError):
        return ()
    raise GradingError(f"missing credentials for process {pid}")


def live_pids(uid):
    return [
        int(p) for p in os.listdir("/proc") if p.isdigit() and uid in process_uids(p)
    ]


def end_lane_process(pid, uid):
    """A pidfd preserves identity even when the numeric PID gets recycled."""
    try:
        fd = os.pidfd_open(pid)
    except ProcessLookupError:
        return
    try:
        if uid not in process_uids(pid):
            return
        try:
            signal.pidfd_send_signal(fd, signal.SIGKILL)
        except ProcessLookupError:
            pass
        try:
            os.waitid(os.P_PIDFD, fd, os.WEXITED | os.WNOHANG)
        except ChildProcessError:
            pass  # A descendant may not have been adopted yet.
    finally:
        os.close(fd)


def broadcast_kill(uid, gid):
    # A lane-credentialed helper can signal a changing set of descendants in
    # one kernel operation. Its exit status alone says nothing about survivors.
    code = """import os, signal
try:
    os.kill(-1, signal.SIGKILL)
except (ProcessLookupError, PermissionError):
    pass
"""
    subprocess.run(
        [PYTHON, "-I", "-S", "-c", code],
        cwd="/",
        user=uid,
        group=gid,
        extra_groups=[],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=5,
        check=True,
    )


def kill_user(uid, gid, seconds=10.0):
    """Require two empty snapshots. Every visible matching group must disappear."""
    end = time.monotonic() + seconds
    broadcast_kill(uid, gid)
    quiet = False
    while time.monotonic() < end:
        pids = live_pids(uid)
        if not pids and quiet:
            return
        quiet = not pids
        for pid in pids:
            end_lane_process(pid, uid)
        time.sleep(0.02)
    raise GradingError("lane processes could not be cleared")


def _read_ints(path, keys):
    out = {}
    try:
        with open(path, encoding="ascii") as f:
            for line in f:
                parts = line.split()
                if len(parts) >= 2 and parts[0].rstrip(":") in keys:
                    out[parts[0].rstrip(":")] = int(parts[1])
    except (OSError, ValueError):
        pass
    return out


def free_memory():
    """Bytes of memory still free for the runs, or None when it cannot be read."""
    try:
        with open("/sys/fs/cgroup/memory.max", encoding="ascii") as f:
            limit = f.read().strip()
        with open("/sys/fs/cgroup/memory.current", encoding="ascii") as f:
            current = int(f.read().strip())
        if limit != "max":
            cache = _read_ints(
                "/sys/fs/cgroup/memory.stat", ("active_file", "inactive_file")
            )
            return int(limit) - (current - sum(cache.values()))
    except (OSError, ValueError):
        pass
    info = _read_ints("/proc/meminfo", ("MemAvailable",))
    if "MemAvailable" in info:
        return info["MemAvailable"] * 1024
    return None


def heaviest_user(uids):
    """The uid among `uids` whose processes hold the most resident memory."""
    totals = dict.fromkeys(uids, 0)
    try:
        names = os.listdir("/proc")
    except OSError:
        return None
    for name in names:
        if not name.isdigit():
            continue
        vals = {}
        try:
            with open(f"/proc/{name}/status", encoding="ascii", errors="replace") as f:
                for line in f:
                    if line.startswith(("Uid:", "VmRSS:")):
                        vals[line[:4]] = line.split()[1]
        except OSError:
            continue
        try:
            uid = int(vals.get("Uid:", "-1"))
            rss = int(vals.get("VmRS", "0"))
        except ValueError:
            continue
        if uid in totals:
            totals[uid] += rss
    best = max(totals.items(), key=lambda kv: kv[1])
    return best[0] if best[1] > 0 else None


def disk_low():
    try:
        st = os.statvfs(RUNS)
    except OSError:
        return False
    return st.f_bavail * st.f_frsize < DISK_FLOOR


# ---------------------------------------------------------------------------------------------
# Preparing /app


def read_collection_file(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise GradingError("a collection receipt is not a regular file")
        return stream.read()


def collected_json(path, digest):
    data = read_collection_file(path)
    if hashlib.sha256(data).hexdigest() != digest:
        raise GradingError("a collection receipt arrived changed")
    result = json.loads(data.decode("utf-8"))
    if not isinstance(result, dict):
        raise GradingError("a collection receipt is malformed")
    return result


def delivered_file(path, size, deadline):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        before = os.fstat(stream.fileno())
        if not stat.S_ISREG(before.st_mode) or before.st_size != size:
            raise GradingError("a delivered file arrived changed")
        digest = hashlib.sha256()
        read_size = 0
        while block := stream.read(1 << 20):
            if time.monotonic() >= deadline:
                raise GradingError(
                    "delivery integrity check exceeded its time allowance"
                )
            digest.update(block)
            read_size += len(block)
        after = os.fstat(stream.fileno())
        if (
            read_size != size
            or after.st_size != size
            or after.st_mtime_ns != before.st_mtime_ns
            or after.st_ctime_ns != before.st_ctime_ns
        ):
            raise GradingError("a delivered file changed during verification")
    return digest.hexdigest()


def check_collected_tree(record, inventory, modes, deadline):
    """Check the transferred names, types and contents before restoring modes."""
    root = os.fsencode(APP)
    if not stat.S_ISDIR(os.lstat(root).st_mode):
        raise GradingError("the delivered tree root is not a directory")
    seen = set()
    files = set()
    byte_count = 0
    pending = [root]
    while pending:
        directory = pending.pop()
        with os.scandir(directory) as entries:
            for entry in entries:
                if time.monotonic() >= deadline:
                    raise GradingError(
                        "delivery integrity check exceeded its time allowance"
                    )
                name = os.path.relpath(entry.path, root).decode("utf-8")
                expected = inventory.get(name)
                if not isinstance(expected, dict):
                    raise GradingError(
                        "an unrecorded entry arrived in the delivered tree"
                    )
                mode = entry.stat(follow_symlinks=False).st_mode
                seen.add(name)
                if stat.S_ISDIR(mode):
                    actual = {"kind": "directory"}
                    pending.append(entry.path)
                elif stat.S_ISLNK(mode):
                    target = os.readlink(entry.path).decode("utf-8")
                    if target.startswith("/"):
                        raise GradingError("a delivered link is not relative")
                    actual = {"kind": "symlink", "target": target}
                elif stat.S_ISREG(mode):
                    size = expected.get("size")
                    if type(size) is not int or size < 0:
                        raise GradingError(
                            "a delivered file has an invalid receipt size"
                        )
                    digest = delivered_file(entry.path, size, deadline)
                    actual = {"kind": "file", "size": size, "sha256": digest}
                    files.add(name)
                    byte_count += size
                else:
                    raise GradingError(
                        "a delivered entry is neither a file, directory nor link"
                    )
                if actual != expected:
                    raise GradingError("a delivered entry arrived changed")
    if (
        seen != inventory.keys()
        or files != modes.keys()
        or record.get("entries") != len(seen)
        or record.get("files") != len(files)
        or record.get("bytes") != byte_count
        or any(
            type(mode) is not int or not 0 <= mode <= 0o7777 for mode in modes.values()
        )
    ):
        raise GradingError(
            "the delivered tree is incomplete or its inventory is malformed"
        )


def read_record():
    """Validate the collection record and exact tree before any submission code runs."""
    try:
        data = read_collection_file(RECORD)
        record = json.loads(data.decode("utf-8"))
        if (
            not isinstance(record, dict)
            or type(record.get("version")) is not int
            or record["version"] != 1
        ):
            raise GradingError("the collection record has an unknown format")
        if record.get("failure_kind") == "submission":
            if isinstance(record.get("problem"), str) and record["problem"]:
                return record, {}
            raise GradingError("the collection refusal has no reason")
        if "problem" not in record or "failure_kind" not in record:
            raise GradingError("the collection record has no status")
        if record["problem"] is not None or record["failure_kind"] is not None:
            raise GradingError("the collection did not finish")
        modes = collected_json(MODES, record.get("modes_sha256"))
        inventory = collected_json(
            os.path.join(COLLECTED, "inventory.json"), record.get("inventory_sha256")
        )
        check_collected_tree(record, inventory, modes, time.monotonic() + SCAN_SECONDS)
    except (OSError, ValueError) as error:
        raise GradingError(
            "a collection receipt or delivery is missing or unreadable"
        ) from error
    return record, modes


def restore_modes(modes):
    """Execute bits recorded when the work was collected (a stored copy may lose them)."""
    for rel, mode in modes.items():
        if not isinstance(rel, str) or not isinstance(mode, int):
            continue
        p = os.path.join(APP, rel)
        st = os.lstat(p)
        if stat.S_ISREG(st.st_mode) and mode & 0o111:
            os.chmod(p, (st.st_mode & 0o7777) | (mode & 0o555))


def raise_walk_error(exc):
    raise exc


def lock_app():
    """Make every delivered entry read-only before any codec starts."""
    for root, dirs, files in os.walk(APP, onerror=raise_walk_error):
        for name in dirs + files:
            p = os.path.join(root, name)
            st = os.lstat(p)
            os.chown(p, 0, 0, follow_symlinks=False)
            if not stat.S_ISLNK(st.st_mode):
                os.chmod(
                    p,
                    (st.st_mode & 0o555)
                    | 0o444
                    | (0o111 if stat.S_ISDIR(st.st_mode) else 0),
                )
    os.chown(APP, 0, 0)
    os.chmod(APP, 0o755)


def generated_code_lines(data, name):
    """Lines holding `name` that do not start as a comment (counting stops at GENERATED_LINES)."""
    n = 0
    start = 0
    while n < GENERATED_LINES:
        i = data.find(name, start)
        if i < 0:
            return n
        ls = data.rfind(b"\n", 0, i) + 1
        le = data.find(b"\n", i)
        le = len(data) if le < 0 else le
        if not data[ls:le].lstrip().startswith(COMMENT_START):
            n += 1
        start = le + 1
    return n


def scan_file(data, tokens):
    """Byte signatures; code names and format prefixes require provenance review."""
    found = []
    if data[:4] == b"\xca\xfe\xba\xbe":
        found.append("class file")
    if JAVA_PACKAGE.search(data):
        found.append("third-party EXI code (Java package)")
    if b"\0" in data[:8192]:
        for sig in CLASS_PATHS:
            if sig in data:
                found.append(f"third-party EXI code ({sig.decode()})")
    for sig in GENERATED:
        if generated_code_lines(data, sig) >= GENERATED_LINES:
            found.append(f"third-party EXI code ({sig.decode()})")
    for m in HEX_RUN.finditer(data):
        run = m.group()
        if any(run[i : i + 12] in tokens for i in range(len(run) - 11)):
            found.append("private case material")
            break
    return found


def scan_app(tokens, deadline):
    """Scan every file with bounded memory; only private-case material rejects here.

    Names and byte signatures cannot prove code origin or a complete file format.
    They flag mandatory source/provenance review before trial qualification.
    """
    findings, notes = [], []
    for root, dirs, files in os.walk(APP, onerror=raise_walk_error):
        dirs.sort()
        for name in sorted(files):
            if time.monotonic() >= deadline:
                raise GradingError(
                    "delivery scan exceeded its infrastructure time budget"
                )
            p = os.path.join(root, name)
            rel = os.path.relpath(p, APP)
            st = os.lstat(p)
            if not stat.S_ISREG(st.st_mode):
                continue
            low = name.lower()
            if low.endswith((".jar", ".class")) or low.startswith("libjvm"):
                notes.append("review possible Java/JVM artifact name: " + rel)
            seen = set()
            tail = b""
            first = True
            with open(p, "rb") as f:
                while chunk := f.read(SCAN_CHUNK_BYTES):
                    if time.monotonic() >= deadline:
                        raise GradingError(
                            "delivery scan exceeded its infrastructure time budget"
                        )
                    data = tail + chunk
                    for what in scan_file(data, tokens):
                        if what == "class file" and not first:
                            continue
                        if what in seen:
                            continue
                        seen.add(what)
                        if what == "private case material":
                            findings.append(f"{what}: {rel}")
                        else:
                            notes.append(f"source provenance review ({what}): {rel}")
                    tail = data[-128:]
                    first = False
    if time.monotonic() >= deadline:
        raise GradingError("delivery scan exceeded its infrastructure time budget")
    return findings, notes


# ---------------------------------------------------------------------------------------------
# Running one case


def writable_dirs():
    """Directories of this machine any user may write to, where a run could leave files."""
    skip = {"/proc", "/sys", "/dev", TESTS, APP, RUNS}
    found = []
    for root, dirs, _files in os.walk("/", onerror=raise_walk_error):
        dirs[:] = [d for d in dirs if os.path.join(root, d) not in skip]
        try:
            st = os.lstat(root)
        except FileNotFoundError:
            continue
        if stat.S_ISDIR(st.st_mode) and st.st_mode & 0o002:
            found.append(root)
    for extra in ("/dev/shm", "/dev/mqueue"):
        try:
            st = os.lstat(extra)
        except FileNotFoundError:
            continue
        if stat.S_ISDIR(st.st_mode) and st.st_mode & 0o002:
            found.append(extra)
    return found


WRITABLE = []


def clear_leftovers(uid):
    """Remove this lane's entries. Missing entries may belong to a concurrently finished lane."""
    for top in WRITABLE:
        with os.scandir(top) as entries:
            mine = []
            for entry in entries:
                try:
                    if entry.stat(follow_symlinks=False).st_uid == uid:
                        mine.append(entry.path)
                except FileNotFoundError:
                    continue
        for path in mine:
            if not remove_tree(path, 120):
                raise GradingError("could not clear a shared writable directory")


IPC_TABLES = (
    ("shm", "shmid", "shmctl"),
    ("sem", "semid", "semctl"),
    ("msg", "msqid", "msgctl"),
)


def ipc_objects(uid):
    objects = []
    for table, column, call in IPC_TABLES:
        with open("/proc/sysvipc/" + table, "rb") as f:
            headers = f.readline().split()
            uid_col, creator_col, id_col = [
                headers.index(k) for k in (b"uid", b"cuid", column.encode())
            ]
            for line in f:
                fields = line.split()
                if uid in (int(fields[uid_col]), int(fields[creator_col])):
                    objects.append((call, int(fields[id_col])))
    return objects


def clear_ipc(uid, gid):
    objects = ipc_objects(uid)
    if not objects:
        return
    # IPC_RMID requires owner/creator credentials in ordinary containers. Run
    # the fixed helper as this lane, so ID reuse cannot target another owner.
    helper = """import ctypes, errno, json, sys
libc = ctypes.CDLL(None, use_errno=True)
for call, ident in json.load(sys.stdin):
    fn = getattr(libc, call)
    result = fn(ident, 0, 0)  # IPC_RMID is zero for all three interfaces
    if result == -1 and ctypes.get_errno() not in (errno.EIDRM, errno.EINVAL):
        sys.exit(1)
"""
    subprocess.run(
        [PYTHON, "-I", "-S", "-c", helper],
        input=json.dumps(objects).encode(),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        cwd="/",
        user=uid,
        group=gid,
        extra_groups=[],
        timeout=10,
        check=True,
    )
    if ipc_objects(uid):
        raise GradingError("could not clear lane IPC objects")


def stage(case, work, user):
    src = os.path.join(CASES, case["id"])
    for name in os.listdir(src):
        dst = os.path.join(work, name)
        shutil.copyfile(os.path.join(src, name), dst)
        os.chown(dst, 0, 0)
        os.chmod(dst, 0o444)
    os.chown(work, user.pw_uid, user.pw_gid)
    os.chmod(work, 0o700)


def read_output(path, uid):
    """The run's output file: a regular file of the lane's user with one link, within the cap."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as exc:
        if exc.errno in (
            errno.ENOENT,
            errno.ENOTDIR,
            errno.EACCES,
            errno.ELOOP,
            errno.ENXIO,
        ):
            return None
        raise
    try:
        st = os.fstat(fd)
        if (
            not stat.S_ISREG(st.st_mode)
            or st.st_uid != uid
            or st.st_nlink != 1
            or st.st_size > OUT_CAP
        ):
            return None
        parts = []
        size = 0
        while size <= OUT_CAP:
            chunk = os.read(fd, 1 << 20)
            if not chunk:
                break
            parts.append(chunk)
            size += len(chunk)
        return b"".join(parts) if size <= OUT_CAP else None
    finally:
        os.close(fd)


MEMORY_LOCK = threading.Lock()


def watch(proc, end, uid, lane_uids):
    """Use the trusted observation time for both successful and timed-out waits."""
    while True:
        remaining = end - time.monotonic()
        if remaining <= 0:
            return "timeout"
        try:
            proc.wait(timeout=min(POLL, remaining))
            return "ok" if time.monotonic() < end else "timeout"
        except subprocess.TimeoutExpired:
            pass
        if time.monotonic() >= end:
            return "timeout"
        if disk_low():
            raise GradingError("shared grading filesystem has insufficient free space")
        free = free_memory()
        if free is not None and free < MEMORY_MARGIN:
            raise GradingError("shared grading machine has insufficient free memory")


def launch_time(fd, earliest):
    """Read the trusted pre-exec monotonic timestamp. Setup has its own time budget."""
    if not select.select([fd], [], [], SETUP_SECONDS)[0]:
        raise GradingError("codec setup timed out")
    size = len(READY) + 8
    message = os.read(fd, size + 1)
    if len(message) != size or not message.startswith(READY):
        raise GradingError("codec setup failed")
    started = struct.unpack("!Q", message[len(READY) :])[0] / 1e9
    if not earliest <= started <= time.monotonic():
        raise GradingError("invalid codec launch timestamp")
    return started


def finish_lane(proc, user):
    try:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=10)
    finally:
        kill_user(user.pw_uid, user.pw_gid)
        clear_leftovers(user.pw_uid)
        clear_ipc(user.pw_uid, user.pw_gid)


def run_codec(
    case: dict, work: str, user: pwd.struct_passwd, lane_uids: list[int]
) -> tuple[bytes | None, str, float]:
    """Run one lane with trusted timing and accept output only after cleanup.

    Args:
        case: Trusted case metadata, including direction, schemas, limit and gold kind.
        work: Fresh directory already staged for this lane's account.
        user: Dedicated lane credentials; no other run may use this account.
        lane_uids: Stable lane ordering used to choose one permitted CPU.

    Returns:
        Output bytes or None, completion status, and elapsed seconds. Known
        verifier timeouts and wrong exits are candidate outcomes.

    Raises:
        GradingError: Setup, cleanup or an unexplained SIGKILL makes attribution
            uncertain. No output or numerical score is accepted in that case.
        OSError: Trusted pipe, process or output I/O fails.
    """
    uid = user.pw_uid
    allowed = sorted(os.sched_getaffinity(0))
    cpu = allowed[lane_uids.index(uid) % len(allowed)]
    env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": work,
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "TMPDIR": work,
    }
    with ExitStack() as readers:
        with ExitStack() as execution, ExitStack() as writers:
            ready, ready_w = os.pipe()
            readers.callback(os.close, ready)
            writers.callback(os.close, ready_w)
            errors, errors_w = os.pipe()
            readers.callback(os.close, errors)
            writers.callback(os.close, errors_w)
            cmd = [
                PYTHON,
                "-I",
                "-S",
                __file__,
                "--launch-codec",
                str(uid),
                str(user.pw_gid),
                str(cpu),
                str(ready_w),
                str(errors_w),
                case["dir"],
                "--schemas",
                "schemas.txt" if case["schemas"] else "none",
                "--options",
                "options.json",
                case["input"],
                "out",
            ]
            earliest = time.monotonic()
            proc = subprocess.Popen(
                cmd,
                cwd=work,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                pass_fds=(ready_w, errors_w),
            )
            execution.callback(finish_lane, proc, user)
            writers.close()
            started = launch_time(ready, earliest)
            status = watch(proc, started + case["limit"], uid, lane_uids)
            elapsed = time.monotonic() - started
        os.set_blocking(errors, False)
        if os.read(errors, 1):
            raise GradingError("codec setup or trusted launch failed")
        if status == "ok":
            if proc.returncode == -signal.SIGKILL:
                raise GradingError(
                    "codec was killed without an attributable limit violation"
                )
            expected = 3 if case["gold"]["kind"] == "error" else 0
            if proc.returncode != expected:
                status = "exit"
        out = read_output(os.path.join(work, "out"), uid) if status == "ok" else None
        return out, status, elapsed


def run_case(case, user, lane_uids):
    """Return an output only after cleanup succeeds, including its fresh work directory."""
    try:
        work = tempfile.mkdtemp(prefix="case-", dir=RUNS)
        try:
            stage(case, work, user)
            return run_codec(case, work, user, lane_uids)
        finally:
            if not remove_tree(work):
                raise GradingError("could not clear the case directory")
    except (OSError, subprocess.SubprocessError) as exc:
        raise GradingError(f"case infrastructure failed: {type(exc).__name__}") from exc


# ---------------------------------------------------------------------------------------------
# Scoring


def bit(data, i):
    return (data[i >> 3] >> (7 - (i & 7))) & 1


def first_diff(a, b, start, end):
    """First bit position in [start, end) where a differs from b (b is long enough)."""
    i = start
    while i < end and i & 7:
        if (i >> 3) >= len(a) or bit(a, i) != bit(b, i):
            return i
        i += 1
    while i + 8 <= end:
        j = i >> 3
        if j >= len(a):
            return i
        if a[j] != b[j]:
            for k in range(8):
                if bit(a, i + k) != bit(b, i + k):
                    return i + k
        i += 8
    while i < end:
        if (i >> 3) >= len(a) or bit(a, i) != bit(b, i):
            return i
        i += 1
    return None


def credit(k, n, gold):
    """Partial credit k of n, with the exact-only rule for short cases and the half rule for
    real-size ones."""
    if n <= 0:
        return 0.0
    if k >= n:
        return 1.0
    events = gold["events"]
    if events < gold.get("exact_below", EXACT_BELOW_DEFAULT):
        return 0.0
    p = k / n
    if events >= REAL_SIZE:
        return 0.5 * p
    return p


def score_bits(out: bytes, gold: dict[str, Any], *, canonical: bool = False) -> float:
    """Score the matching event prefix, including canonical stream completion.

    Called by score for bit-packed and byte-aligned encodings. This function
    performs no I/O and does not mutate its arguments.

    Args:
        out: Submitted encoded bytes.
        gold: Trusted base64 bytes, header bit count, event-end bit bounds and
            event count, with an optional exact-only threshold.
        canonical: Whether the supplied options require Canonical EXI.

    Returns:
        Credit in [0, 1]. Matching events with a wrong length or nonzero
        canonical terminal padding retain at most all but the last event,
        subject to the existing short-case and real-size partial-credit rules.
        Ordinary unused terminal bits do not affect credit.
    """
    g = base64.b64decode(gold["bytes"])
    hb = gold["hdr_bits"]
    bounds = gold["bounds"]
    if first_diff(out, g, 0, hb) is not None:
        return 0.0
    end = bounds[-1]
    d = first_diff(out, g, hb, end)
    n = len(bounds)
    if d is None:
        if len(out) == len(g) and (
            not canonical or not any(bit(out, i) for i in range(end, len(out) * 8))
        ):
            return 1.0
        k = n - 1
    else:
        k = 0
        for b in bounds:
            if b <= d:
                k += 1
            else:
                break
        k = min(k, n - 1)
    return credit(k, n, gold)


def score_channels(out, gold):
    g = base64.b64decode(gold["bytes"])
    hdr = gold["hdr_bits"] // 8
    if out[:hdr] != g[:hdr]:
        return 0.0
    body = out[hdr:]
    segs = [base64.b64decode(s) for s in gold["segments"]]
    n = len(segs)
    off = 0
    k = 0
    for s in segs:
        if body[off : off + len(s)] == s:
            k += 1
            off += len(s)
        else:
            break
    if k == n and off != len(body):
        k = n - 1
    return credit(k, n, gold)


def inflate_streams(body, limit_bytes, limit_count):
    out = []
    pos = 0
    total = 0
    while pos < len(body) and len(out) < limit_count:
        d = zlib.decompressobj(-15)
        try:
            chunk = d.decompress(body[pos:], limit_bytes - total + 1)
        except zlib.error:
            break
        total += len(chunk)
        if total > limit_bytes or not d.eof:
            break
        used = len(body) - pos - len(d.unused_data)
        if used <= 0:
            break
        out.append(chunk)
        pos += used
    return out, pos


def score_streams(out, gold):
    g = base64.b64decode(gold["bytes"])
    hdr = gold["hdr_bits"] // 8
    if out[:hdr] != g[:hdr]:
        return 0.0
    streams = [base64.b64decode(s) for s in gold["segments"]]
    n = len(streams)
    cap = 4 * max(1, sum(len(s) for s in streams))
    got, pos = inflate_streams(out[hdr:], cap, n + 5)
    k = 0
    for a, b in zip(got, streams):
        if a == b:
            k += 1
        else:
            break
    if k == n and (len(got) != n or pos != len(out) - hdr):
        k = n - 1
    return credit(k, n, gold)


def unique_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("duplicate JSON object key")
        obj[key] = value
    return obj


def invalid_number(token):
    # Decoded events encode numeric EXI values as strings. The error index
    # is the only JSON number in either output shape, and it is integral.
    raise ValueError("unexpected numeric token")


def read_json(line):
    return json.loads(
        line,
        object_pairs_hook=unique_object,
        parse_constant=invalid_number,
        parse_float=invalid_number,
    )


def equal_event(got, want):
    if type(got) is not type(want):
        return False
    if isinstance(want, dict):
        return got.keys() == want.keys() and all(
            equal_event(got[k], v) for k, v in want.items()
        )
    if isinstance(want, list):
        return len(got) == len(want) and all(
            equal_event(a, b) for a, b in zip(got, want)
        )
    return got == want


def score_decode(out, gold):
    want = gold["decoded"]
    n = len(want)
    k = 0
    for i, ln in enumerate(io.BytesIO(out)):
        if i >= n:
            k = min(k, n - 1)
            break
        try:
            obj = read_json(ln.decode("utf-8"))
        except (ValueError, RecursionError):
            break
        if not equal_event(obj, want[i]):
            break
        k += 1
    return credit(k, n, gold)


def score_error(out, gold):
    try:
        lines = io.BytesIO(out)
        obj = read_json(lines.readline().decode("utf-8"))
        if lines.read(1):
            return 0.0
    except (ValueError, RecursionError):
        return 0.0
    if not isinstance(obj, dict) or set(obj) != {"error", "event"}:
        return 0.0
    if obj["error"] not in ("value", "structure"):
        return 0.0
    if obj.get("event") != gold["event"] or type(obj.get("event")) is not int:
        return 0.0
    return 1.0 if obj.get("error") == gold["error"] else 0.5


def score(case: dict[str, Any], out: bytes | None) -> float:
    """Dispatch a trusted case and optional output to its pure scoring rule.

    Args:
        case: Direction, family, gold record and the canonical flag loaded from
            the trusted options file by load_cases.
        out: Submitted bytes, or None for a missing or unusable output.

    Returns:
        Case credit in [0, 1], without changing the case or its gold record.

    Raises:
        GradingError: The trusted gold record names an unsupported output kind.
    """
    if out is None:
        return 0.0
    gold = dict(case["gold"])
    gold["exact_below"] = EXACT_BELOW.get(case.get("family"), EXACT_BELOW_DEFAULT)
    kind = gold["kind"]
    if case["dir"] == "decode":
        return score_decode(out, gold)
    if kind == "error":
        return score_error(out, gold)
    if kind == "bits":
        return score_bits(out, gold, canonical=case.get("canonical", False))
    if kind == "channels":
        return score_channels(out, gold)
    if kind == "streams":
        return score_streams(out, gold)
    raise GradingError("unknown expected-output kind " + kind)


# ---------------------------------------------------------------------------------------------


def load_cases() -> tuple[list[dict[str, Any]], frozenset[bytes]]:
    """Load trusted cases and bind canonical mode to each case's options.

    Called before grade; reads only the baked case store and checks its roster.

    Returns:
        Case records with Boolean canonical flags and protected token bytes.

    Raises:
        GradingError: Trusted input files, options or fixed roster are invalid.
    """
    try:
        with open(os.path.join(TESTS, "cases.jsonl"), encoding="utf-8") as f:
            cases = [json.loads(line) for line in f if line.strip()]
        with open(os.path.join(TESTS, "tokens.json"), encoding="utf-8") as f:
            tokens = frozenset(t.encode() for t in json.load(f))
    except (OSError, ValueError) as e:
        raise GradingError("the case files are missing or unreadable") from e
    counts = {}
    for c in cases:
        counts[c["family"]] = counts.get(c["family"], 0) + 1
        if not os.path.isdir(os.path.join(CASES, c["id"])):
            raise GradingError("case folder missing: " + c["id"])
        try:
            with open(
                os.path.join(CASES, c["id"], "options.json"), encoding="utf-8"
            ) as f:
                options = json.load(f)
        except (OSError, ValueError) as exc:
            raise GradingError("the case options are missing or unreadable") from exc
        if (
            not isinstance(options, dict)
            or type(options.get("canonical", False)) is not bool
        ):
            raise GradingError("the canonical option must be Boolean")
        c["canonical"] = options.get("canonical", False)
    if counts != COUNTS:
        raise GradingError(
            f"case counts differ from the fixed denominators: {counts!r}"
        )
    if not os.path.isdir(ISO_DIR):
        raise GradingError("the ISO 15118-20 schemas are missing")
    return cases, tokens


def grade(cases, users, metrics, started):
    """Runs every case over the lanes; returns {case id: (score, status, seconds)}."""
    stop_at = started + VERIFIER_SECONDS - FINISH_SECONDS
    lane_uids = [u.pw_uid for u in users]
    results = {}
    faults = []
    lock = threading.Lock()
    queue = sorted(
        cases, key=lambda c: c["limit"]
    )  # popped from the end: longest limits first

    def worker(user):
        while True:
            with lock:
                if not queue or faults:
                    return
                c = queue.pop()
            if time.monotonic() + c["limit"] + CASE_OVERHEAD > stop_at:
                # the checking machine ran short of time: no case may score 0 for that
                with lock:
                    faults.append("the time left could not run every case")
                return
            try:
                out, status, secs = run_case(c, user, lane_uids)
            except GradingError as e:
                with lock:
                    faults.append(str(e))
                return
            try:
                s = score(c, out)
            except GradingError as e:
                with lock:
                    faults.append(str(e))
                return
            except Exception as e:  # noqa: BLE001 - a malformed output scores 0, noted
                s = 0.0
                with lock:
                    metrics["notes"].append(
                        f"{c['id']}: output not scorable ({type(e).__name__})"
                    )
            with lock:
                results[c["id"]] = (s, status, round(secs, 3))

    threads = [threading.Thread(target=worker, args=(u,)) for u in users]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    if faults:
        raise GradingError(faults[0])
    return results


def summarise(cases, results, metrics):
    reward = 0.0
    for fam, w in FAMILIES.items():
        fc = [c for c in cases if c["family"] == fam]
        got = [results[c["id"]] for c in fc]
        frac = sum(r[0] for r in got) / COUNTS[fam]
        reward += w * frac
        statuses = {}
        for r in got:
            statuses[r[1]] = statuses.get(r[1], 0) + 1
        by = {}
        for c, r in zip(fc, got):
            for tag in c.get("tags", []):
                a = by.setdefault(tag, [0.0, 0])
                a[0] += r[0]
                a[1] += 1
        metrics["families"][fam] = {
            "score": round(frac, 6),
            "weight": w,
            "cases": len(fc),
            "exact": sum(1 for r in got if r[0] == 1.0),
            "statuses": statuses,
            "slowest_seconds": max((r[2] for r in got), default=0.0),
            "by_tag": {k: round(v[0] / v[1], 4) for k, v in sorted(by.items())},
        }
    metrics["cases"] = {k: v[0] for k, v in sorted(results.items())}
    metrics["reward"] = round(reward, 6)
    metrics["digest"] = hashlib.sha256(
        json.dumps(metrics["cases"], sort_keys=True).encode()
    ).hexdigest()
    return reward


def raw_score_report(metrics):
    """Unweighted fraction of fully correct cases, before partial-credit shaping."""
    families = metrics["families"]
    if families and set(families) != set(COUNTS):
        raise GradingError("incomplete family counts for raw score")
    if not families and not metrics["flags"]:
        raise GradingError("raw score has neither results nor a delivery failure")
    components = {}
    for family, total in COUNTS.items():
        result = families.get(family)
        passed = result["exact"] if result is not None else 0
        evaluated = result["cases"] if result is not None else 0
        if (
            type(passed) is not int
            or not 0 <= passed <= total
            or (result is not None and evaluated != total)
        ):
            raise GradingError("invalid raw counts for " + family)
        components[family] = {
            "passed": passed,
            "total": total,
            "evaluated": evaluated,
        }
    passed = sum(c["passed"] for c in components.values())
    total = sum(COUNTS.values())
    return {
        "score_raw": passed / total,
        "passed": passed,
        "total": total,
        "unit": "fully_correct_case",
        "components": components,
        "reward_formula": {"name": "exi_family_weighted_prefix", "version": 1},
    }


def publish_result(outputs, metrics, reward):
    """Publish the reward last; remove the entire result if publication fails."""
    try:
        raw = raw_score_report(metrics)
        metrics["reward"] = round(reward, 6)
        outputs.write("metrics.json", json.dumps(metrics, indent=1, sort_keys=True))
        outputs.write("score_raw.json", json.dumps(raw, indent=1, sort_keys=True))
        outputs.write("reward.txt", f"{reward:.6f}\n")
    except BaseException:
        outputs.remove(OUTPUT_NAMES)
        raise


def main():
    started = time.monotonic()
    metrics = {"families": {}, "flags": [], "notes": [], "cases": {}}
    metrics["oom_score_adj_before_cases"] = protect_self()
    metrics["adopts_orphans"] = become_subreaper()
    metrics["room_reserved"] = reserve_room()
    metrics["logs_closed"] = close_logs()
    outputs = Outputs(LOGS)
    metrics["output_folder_closed"] = outputs.closed

    def finish(reward):
        give_back_room()
        publish_result(outputs, metrics, reward)

    if not (metrics["logs_closed"] and outputs.closed and metrics["adopts_orphans"]):
        raise GradingError("could not establish checker boundaries")
    cases, tokens = load_cases()
    try:
        users = [pwd.getpwnam(u) for u in RUN_USERS]
    except KeyError as e:
        raise GradingError("run user missing") from e
    record, modes = read_record()
    metrics["collection"] = {
        k: record.get(k) for k in ("problem", "removed", "rewritten", "files", "bytes")
    }
    if record.get("problem"):
        metrics["flags"].append(
            "the delivered tree could not be prepared: " + str(record["problem"])[:300]
        )
        finish(0.0)
        return
    if not os.path.isdir(APP) or not os.path.lexists(EXI):
        metrics["flags"].append("no /app/exi")
        finish(0.0)
        return
    os.makedirs(RUNS, exist_ok=True)
    os.chown(RUNS, 0, 0)
    os.chmod(RUNS, 0o711)
    restore_modes(modes)
    lock_app()
    findings, notes = scan_app(tokens, time.monotonic() + SCAN_SECONDS)
    metrics["notes"].extend(notes[:50])
    if findings:
        metrics["flags"].extend(findings[:50])
        finish(0.0)
        return
    lane_ids = {u.pw_uid for u in users}
    if (
        0 in lane_ids
        or len(lane_ids) != len(RUN_USERS)
        or any(u.pw_gid == 0 for u in users)
    ):
        raise GradingError("unsafe run user identities")
    for u in users:
        kill_user(u.pw_uid, u.pw_gid)
    WRITABLE[:] = writable_dirs()
    for u in users:
        clear_leftovers(u.pw_uid)
        clear_ipc(u.pw_uid, u.pw_gid)
    results = grade(cases, users, metrics, started)
    metrics["notes"] = metrics["notes"][:200]
    reward = summarise(cases, results, metrics)
    finish(reward)


if __name__ == "__main__":
    try:
        if sys.argv[1:2] == ["--launch-codec"]:
            sys.exit(launch_codec(sys.argv[2:]))
        main()
    except GradingError as e:
        sys.stderr.write(f"grading set-up fault: {e}\n")
        sys.exit(2)
    except Exception:  # noqa: BLE001 - any other failure is the checker's: no reward
        sys.stderr.write("grading set-up fault:\n" + traceback.format_exc())
        sys.exit(2)
