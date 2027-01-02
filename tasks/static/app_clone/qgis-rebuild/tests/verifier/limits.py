"""Process isolation, physical RSS memory bounds, and bounded I/O for candidate runs.

Enforces per-invocation and aggregate physical RSS limits via /proc/<pid>/stat + SysV shm
(never RLIMIT_AS, which breaks compilers, Qt, GDAL, and memory-mapped libraries), along with
RLIMIT_FSIZE, RLIMIT_CORE=0, RLIMIT_NPROC, seccomp no-network, full UID process cleanup, and
temp directory scrubbing.
"""

from __future__ import annotations

import errno
import json
import os
import selectors
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from .contracts import EvaluationError

_WORKER_LAUNCHER = Path(__file__).resolve().with_name("_worker_exec.py")
_EXEC_ERRNO_PREFIX = b"__QGIS_EXEC_ERRNO__:"
_INFRA_ERR_PREFIX = b"__QGIS_INFRA_ERR__:"

CANDIDATE_EXEC_ERRNOS = frozenset(
    {
        errno.ENOEXEC,
        errno.ENOENT,
        errno.EACCES,
        errno.EISDIR,
        errno.ENOTDIR,
        errno.ELOOP,
        errno.ENAMETOOLONG,
        errno.ETXTBSY,
    }
)
TRANSIENT_LAUNCH_ERRNOS = frozenset(
    {
        errno.EAGAIN,
        errno.ENOMEM,
        errno.ENFILE,
        errno.EMFILE,
        errno.EINTR,
    }
)
LAUNCH_MAX_RETRIES = 4
LAUNCH_BACKOFF_BASE = 0.05
MAX_STREAM_BYTES = 64 << 20  # 64 MiB per stdout/stderr stream
MAX_OUTPUT_FILE_BYTES = 512 << 20  # 512 MiB RLIMIT_FSIZE per file
MAX_NPROC = 512
SHUTDOWN_GRACE_SECONDS = 0.25
SHUTDOWN_POLL_INTERVAL = 0.05
RSS_POLL_INTERVAL = 0.05
PAGE_SIZE = os.sysconf("SC_PAGE_SIZE") if hasattr(os, "sysconf") else 4096

_ACTIVE_UIDS_LOCK = threading.Lock()
_ACTIVE_UIDS: set[int] = set()


@dataclass(frozen=True)
class RunResult:
    """Captured outcome of a single isolated candidate invocation."""

    exit_code: int | None
    stdout: bytes
    stderr: bytes
    stdout_truncated: bool
    stderr_truncated: bool
    elapsed_sec: float
    peak_rss_bytes: int
    failure_reason: str | None = None
    leftover_pids: tuple[int, ...] = ()


def chown_tree(root: str | os.PathLike, uid: int, gid: int) -> None:
    """Recursively chown a tree without following symlinks."""
    try:
        os.chown(root, uid, gid, follow_symlinks=False)
    except OSError:
        return
    if os.path.islink(root) or not os.path.isdir(root):
        return
    for d, dirs, files in os.walk(root, followlinks=False):
        for name in dirs + files:
            p = os.path.join(d, name)
            try:
                os.chown(p, uid, gid, follow_symlinks=False)
            except OSError:
                pass


def _status_is_dead(status_path: str) -> bool:
    try:
        with open(status_path, encoding="utf-8", errors="ignore") as f:
            for line in f:
                if line.startswith("State:"):
                    parts = line.split()
                    return len(parts) >= 2 and parts[1].startswith(("Z", "X"))
    except OSError:
        return True
    return False


def _proc_matches_uid(pid_dir: str, uid: int) -> bool:
    """True for live non-zombie processes matching `uid` (handling multithreaded leaders)."""
    uid_str = str(uid)
    matched_uid = False
    is_dead_leader = False
    threads = 1
    try:
        with open(
            os.path.join(pid_dir, "status"), encoding="utf-8", errors="ignore"
        ) as f:
            for line in f:
                if line.startswith("State:"):
                    parts = line.split()
                    if len(parts) >= 2 and parts[1].startswith(("Z", "X")):
                        is_dead_leader = True
                elif line.startswith("Threads:"):
                    parts = line.split()
                    if len(parts) >= 2 and parts[1].isdigit():
                        threads = int(parts[1])
                elif line.startswith("Uid:"):
                    matched_uid = uid_str in line.split()[1:]
    except OSError:
        return False
    if not matched_uid:
        return False
    if not is_dead_leader:
        return True
    if threads <= 1:
        return False
    task_dir = os.path.join(pid_dir, "task")
    try:
        tids = [t for t in os.listdir(task_dir) if t.isdigit()]
    except OSError:
        return True
    if not tids:
        return True
    return any(
        not _status_is_dead(os.path.join(task_dir, tid, "status")) for tid in tids
    )


def live_user_pids(uid: int) -> list[int]:
    """Return PIDs of live non-zombie processes currently owned by `uid` (excluding self)."""
    if not os.path.isdir("/proc"):
        return []
    self_pid = os.getpid()
    try:
        entries = os.listdir("/proc")
    except OSError:
        return []
    pids: list[int] = []
    for d in entries:
        if d.isdigit():
            pid = int(d)
            if pid != self_pid and _proc_matches_uid(f"/proc/{d}", uid):
                pids.append(pid)
    return pids


def detect_leftover_user_procs(
    uid: int,
    grace: float = SHUTDOWN_GRACE_SECONDS,
    poll_interval: float = SHUTDOWN_POLL_INTERVAL,
) -> list[int]:
    """Return any live processes still owned by `uid` after a brief exit grace period."""
    pids = live_user_pids(uid)
    if not pids or grace <= 0:
        return pids
    deadline = time.monotonic() + grace
    while pids:
        rem = deadline - time.monotonic()
        if rem <= 0:
            break
        time.sleep(min(poll_interval, rem))
        pids = live_user_pids(uid)
    return pids


def kill_user(uid: int) -> None:
    """SIGKILL every process owned by `uid` and wait until none remain."""
    if uid <= 0 or not os.path.isdir("/proc"):
        return
    for _ in range(100):
        pids = live_user_pids(uid)
        if not pids:
            return
        for pid in pids:
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
        time.sleep(0.05)
    raise EvaluationError(f"could not stop all processes for uid {uid}")


def clean_user_temp(uid: int) -> None:
    """Delete files/directories owned by `uid` in shared temp mounts without following symlinks."""
    if uid <= 0:
        return
    for base in ("/tmp", "/var/tmp", "/dev/shm"):
        if not os.path.isdir(base):
            continue
        try:
            with os.scandir(base) as it:
                for entry in it:
                    try:
                        st = entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if st.st_uid != uid:
                        continue
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            shutil.rmtree(entry.path, ignore_errors=True)
                        else:
                            os.unlink(entry.path)
                    except OSError:
                        pass
        except OSError:
            pass


def _shm_bytes_by_uid(uids: set[int]) -> dict[int, int]:
    """Return SysV shared memory bytes charged to each UID in `uids`."""
    totals = {u: 0 for u in uids}
    uid_strs = {str(u): u for u in uids}
    shm_path = Path("/proc/sysvipc/shm")
    if not shm_path.is_file():
        return totals
    try:
        lines = shm_path.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return totals
    if len(lines) < 2:
        return totals
    columns = lines[0].split()
    for row in lines[1:]:
        parts = row.split()
        if len(parts) < len(columns):
            continue
        vals = dict(zip(columns, parts))
        matched: set[int] = set()
        for key in ("uid", "cuid"):
            u = uid_strs.get(vals.get(key, ""))
            if u is not None:
                matched.add(u)
        if matched:
            try:
                sz = int(vals.get("rss", vals.get("size", "0")))
            except ValueError:
                sz = 0
            for u in matched:
                totals[u] += max(0, sz)
    return totals


def rss_bytes_by_uid(uids: Iterable[int]) -> dict[int, int]:
    """Measure physical resident memory (RSS + SysV shm) for each UID in `uids`."""
    uid_set = {int(u) for u in uids if int(u) > 0}
    totals = _shm_bytes_by_uid(uid_set)
    if not uid_set or not os.path.isdir("/proc"):
        return totals
    try:
        entries = os.listdir("/proc")
    except OSError:
        return totals
    for entry in entries:
        if not entry.isdigit():
            continue
        proc_dir = f"/proc/{entry}"
        try:
            st_uid = os.stat(proc_dir).st_uid
            if st_uid not in uid_set:
                continue
            stat_bytes = Path(f"{proc_dir}/stat").read_bytes()
            after_comm = stat_bytes.rsplit(b")", 1)[1].split()
            rss_pages = int(after_comm[21])
            if rss_pages > 0:
                totals[st_uid] += rss_pages * PAGE_SIZE
        except (OSError, IndexError, ValueError):
            continue
    return totals


def run_isolated_command(
    argv: list[str],
    *,
    cwd: Path,
    env: dict[str, str],
    uid: int,
    gid: int,
    timeout_sec: float,
    per_run_rss_bytes: int,
    aggregate_rss_bytes: int,
    all_worker_uids: tuple[int, ...] = (),
    apply_nonet: bool = True,
    max_stream_bytes: int = MAX_STREAM_BYTES,
    stdin_bytes: bytes | None = None,
) -> RunResult:
    """Execute a candidate command isolated under `(uid, gid)` with physical RSS & timeout caps."""
    is_root = os.geteuid() == 0
    monitored_uids = tuple(sorted({uid, *all_worker_uids}))

    t0 = time.monotonic()
    proc: subprocess.Popen | None = None
    stdin_file = None
    last_os_err: OSError | None = None

    launch_cfg = json.dumps(
        {
            "uid": uid,
            "gid": gid,
            "is_root": is_root,
            "apply_nonet": apply_nonet,
            "apply_rlimits": True,
            "max_fsize": MAX_OUTPUT_FILE_BYTES,
            "max_nproc": MAX_NPROC,
            "cwd": str(cwd),
            "env": dict(env),
        }
    )
    launch_argv = [sys.executable, "-I", str(_WORKER_LAUNCHER), launch_cfg, "--", *argv]
    if is_root:
        root_tmp = "/var/lib/qgis-grade/tmp" if os.path.isdir("/var/lib/qgis-grade/tmp") else "/root"
        spawn_cwd = "/"
        spawn_env = {
            "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
            "HOME": "/root",
            "TMPDIR": root_tmp,
            "LC_ALL": "C.UTF-8",
            "LANG": "C.UTF-8",
        }
    else:
        spawn_cwd = str(cwd)
        spawn_env = dict(env)

    with _ACTIVE_UIDS_LOCK:
        _ACTIVE_UIDS.add(uid)

    try:
        if stdin_bytes is not None:
            stdin_file = tempfile.TemporaryFile()
            stdin_file.write(stdin_bytes)
            stdin_file.seek(0)
        for attempt in range(LAUNCH_MAX_RETRIES):
            try:
                if stdin_file is not None:
                    stdin_file.seek(0)
                proc = subprocess.Popen(
                    launch_argv,
                    cwd=spawn_cwd,
                    env=spawn_env,
                    stdin=stdin_file if stdin_file is not None else subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    start_new_session=True,
                )
                break
            except OSError as exc:
                if exc.errno in CANDIDATE_EXEC_ERRNOS:
                    return RunResult(
                        exit_code=None,
                        stdout=b"",
                        stderr=f"exec error: {exc}\n".encode("utf-8", "replace"),
                        stdout_truncated=False,
                        stderr_truncated=False,
                        elapsed_sec=time.monotonic() - t0,
                        peak_rss_bytes=0,
                        failure_reason=f"exec_error:{exc.errno}",
                    )
                if exc.errno in TRANSIENT_LAUNCH_ERRNOS and attempt + 1 < LAUNCH_MAX_RETRIES:
                    last_os_err = exc
                    time.sleep(LAUNCH_BACKOFF_BASE * (2**attempt))
                    continue
                raise EvaluationError(f"failed to spawn candidate command: {exc}") from exc

        if proc is None:
            raise EvaluationError(f"failed to spawn candidate command: {last_os_err}")

        deadline = t0 + timeout_sec
        bufs = [bytearray(), bytearray()]
        truncated = [False, False]
        peak_rss = 0
        failure_reason: str | None = None

        sel = selectors.DefaultSelector()
        streams = (proc.stdout, proc.stderr)
        try:
            for idx, stream in enumerate(streams):
                if stream is not None:
                    os.set_blocking(stream.fileno(), False)
                    sel.register(stream, selectors.EVENT_READ, data=idx)

            next_rss_check = t0
            while sel.get_map() or proc.poll() is None:
                now = time.monotonic()
                if now >= deadline:
                    failure_reason = f"timeout:{timeout_sec:.0f}s"
                    break

                if is_root and now >= next_rss_check:
                    with _ACTIVE_UIDS_LOCK:
                        active_snapshot = set(_ACTIVE_UIDS) | set(monitored_uids)
                    rss_map = rss_bytes_by_uid(active_snapshot)
                    own_rss = rss_map.get(uid, 0)
                    agg_rss = sum(rss_map.values())
                    if own_rss > peak_rss:
                        peak_rss = own_rss
                    if per_run_rss_bytes > 0 and own_rss > per_run_rss_bytes:
                        failure_reason = (
                            f"memory_limit:{own_rss // (1 << 20)}MiB>"
                            f"{per_run_rss_bytes // (1 << 20)}MiB"
                        )
                        break
                    if aggregate_rss_bytes > 0 and agg_rss > aggregate_rss_bytes:
                        max_rss = max(rss_map.values(), default=0)
                        fair_share = aggregate_rss_bytes // max(1, len(rss_map))
                        if own_rss >= max_rss or own_rss > fair_share:
                            failure_reason = (
                                f"aggregate_memory_limit:{agg_rss // (1 << 20)}MiB>"
                                f"{aggregate_rss_bytes // (1 << 20)}MiB"
                            )
                            break
                    next_rss_check = now + RSS_POLL_INTERVAL

                wait_slice = min(RSS_POLL_INTERVAL, max(0.005, deadline - now))
                if sel.get_map():
                    events = sel.select(timeout=wait_slice)
                    for key, _ in events:
                        idx = key.data
                        try:
                            chunk = os.read(key.fd, 65536)
                        except BlockingIOError:
                            continue
                        if not chunk:
                            sel.unregister(key.fileobj)
                            key.fileobj.close()
                            continue
                        if not truncated[idx]:
                            keep = max_stream_bytes - len(bufs[idx])
                            if len(chunk) <= keep:
                                bufs[idx].extend(chunk)
                            else:
                                if keep > 0:
                                    bufs[idx].extend(chunk[:keep])
                                truncated[idx] = True
                else:
                    time.sleep(wait_slice)
        finally:
            sel.close()
            if failure_reason is not None:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except OSError:
                    pass
                try:
                    proc.kill()
                except OSError:
                    pass
                if is_root:
                    kill_user(uid)
            for stream in streams:
                if stream is not None and not stream.closed:
                    stream.close()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                try:
                    proc.kill()
                except OSError:
                    pass
                proc.wait(timeout=5)

        leftover: tuple[int, ...] = ()
        if failure_reason is None and is_root and uid > 0:
            surviving = detect_leftover_user_procs(uid)
            if surviving:
                leftover = tuple(surviving)
                failure_reason = f"leftover_processes:{len(surviving)}"
        if is_root:
            kill_user(uid)
            clean_user_temp(uid)

        stderr_bytes = bytes(bufs[1])
        if (
            failure_reason is None
            and proc.returncode == 126
            and stderr_bytes.startswith(_INFRA_ERR_PREFIX)
        ):
            detail = stderr_bytes[len(_INFRA_ERR_PREFIX) :].decode("utf-8", "replace").strip()
            raise EvaluationError(f"worker isolation launcher failed: {detail}")
        if (
            failure_reason is None
            and proc.returncode == 127
            and stderr_bytes.startswith(_EXEC_ERRNO_PREFIX)
        ):
            head = stderr_bytes[len(_EXEC_ERRNO_PREFIX) :].split(b":", 1)[0].strip()
            try:
                err_no = int(head)
            except ValueError:
                err_no = -1
            if err_no in CANDIDATE_EXEC_ERRNOS:
                failure_reason = f"exec_error:{err_no}"

        return RunResult(
            exit_code=None if failure_reason is not None else proc.returncode,
            stdout=bytes(bufs[0]),
            stderr=stderr_bytes,
            stdout_truncated=truncated[0],
            stderr_truncated=truncated[1],
            elapsed_sec=time.monotonic() - t0,
            peak_rss_bytes=peak_rss,
            failure_reason=failure_reason,
            leftover_pids=leftover,
        )
    finally:
        if stdin_file is not None:
            try:
                stdin_file.close()
            except OSError:
                pass
        with _ACTIVE_UIDS_LOCK:
            _ACTIVE_UIDS.discard(uid)
        if is_root:
            try:
                kill_user(uid)
            finally:
                clean_user_temp(uid)
