"""Process isolation, network containment, physical RSS enforcement, and folder housekeeping."""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from .contracts import EvaluationError

NETNS = ["unshare", "--user", "--map-current-user", "--net", "--"]
SYSTEM_PYTHON = (
    "/usr/bin/python3" if os.path.exists("/usr/bin/python3") else sys.executable
)
MAX_WORKER_UIDS = 16
WORKER_UID_BASE = 10100
PER_RUN_RSS_BYTES = 2 * (1 << 30)  # 2 GiB physical RSS per candidate process tree
SHUTDOWN_GRACE_SECONDS = 0.25
SHUTDOWN_POLL_INTERVAL = 0.05


def processors() -> int:
    """Return available CPU count bounded by cgroup v2 quota when present."""
    n = (
        len(os.sched_getaffinity(0))
        if hasattr(os, "sched_getaffinity")
        else (os.cpu_count() or 1)
    )
    try:
        quota, period = (
            Path("/sys/fs/cgroup/cpu.max").read_text(encoding="utf-8").split()
        )
        if quota != "max":
            n = min(n, max(1, int(quota) // int(period)))
    except (OSError, ValueError):
        pass
    return max(1, n)


def available_memory_bytes() -> int:
    """Return container memory limit (cgroup v2 memory.max) or host MemTotal in bytes."""
    try:
        raw = Path("/sys/fs/cgroup/memory.max").read_text(encoding="utf-8").strip()
        if raw.isdigit():
            return int(raw)
    except OSError:
        pass
    try:
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("MemTotal:"):
                parts = line.split()
                if len(parts) >= 2 and parts[1].isdigit():
                    return int(parts[1]) * 1024
    except OSError:
        pass
    return 8 * (1 << 30)


def bounded_workers(per_worker_rss_bytes: int = PER_RUN_RSS_BYTES) -> int:
    """Bound parallel deterministic workers by CPU count, worker UID pool, and container RAM.

    Reserves 50% of container memory (at least 4 GiB) for the verifier, gold processes, and OS
    page cache so aggregate candidate RSS across concurrent workers cannot OOM the container.
    """
    mem = available_memory_bytes()
    candidate_budget = max(per_worker_rss_bytes, min(mem // 2, mem - 4 * (1 << 30)))
    by_mem = max(1, candidate_budget // max(1, per_worker_rss_bytes))
    return max(1, min(processors(), MAX_WORKER_UIDS, by_mem))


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


def _proc_uid_and_rss(pid_dir: str, uid: int) -> tuple[bool, int]:
    """Return (matches_live_uid, vm_rss_bytes) for /proc/<pid>."""
    uid_str = str(uid)
    matched = False
    dead_leader = False
    threads = 1
    rss_kb = 0
    try:
        with open(
            os.path.join(pid_dir, "status"), encoding="utf-8", errors="ignore"
        ) as f:
            for line in f:
                if line.startswith("State:"):
                    parts = line.split()
                    if len(parts) >= 2 and parts[1].startswith(("Z", "X")):
                        dead_leader = True
                elif line.startswith("Threads:"):
                    parts = line.split()
                    if len(parts) >= 2 and parts[1].isdigit():
                        threads = int(parts[1])
                elif line.startswith("Uid:"):
                    matched = uid_str in line.split()[1:]
                elif line.startswith("VmRSS:"):
                    parts = line.split()
                    if len(parts) >= 2 and parts[1].isdigit():
                        rss_kb = int(parts[1])
    except OSError:
        return False, 0
    if not matched:
        return False, 0
    if not dead_leader:
        return True, rss_kb * 1024
    if threads <= 1:
        return False, 0
    task_dir = os.path.join(pid_dir, "task")
    try:
        tids = [t for t in os.listdir(task_dir) if t.isdigit()]
    except OSError:
        return True, rss_kb * 1024
    if not tids:
        return True, rss_kb * 1024
    alive = any(
        not _status_is_dead(os.path.join(task_dir, tid, "status")) for tid in tids
    )
    return alive, (rss_kb * 1024 if alive else 0)


def live_user_pids_and_rss(uid: int) -> tuple[list[int], int]:
    """Return (live_pids, total_vm_rss_bytes) currently owned by `uid` (excluding self)."""
    if uid <= 0 or not os.path.isdir("/proc"):
        return [], 0
    self_pid = os.getpid()
    try:
        entries = os.listdir("/proc")
    except OSError:
        return [], 0
    pids: list[int] = []
    total_rss = 0
    for d in entries:
        if d.isdigit():
            pid = int(d)
            if pid == self_pid:
                continue
            alive, rss = _proc_uid_and_rss(f"/proc/{d}", uid)
            if alive:
                pids.append(pid)
                total_rss += rss
    return pids, total_rss


def live_user_pids(uid: int) -> list[int]:
    """Return live non-zombie PIDs owned by `uid`."""
    pids, _ = live_user_pids_and_rss(uid)
    return pids


def detect_leftover_user_procs(
    uid: int,
    grace: float = SHUTDOWN_GRACE_SECONDS,
    poll_interval: float = SHUTDOWN_POLL_INTERVAL,
) -> list[int]:
    """Wait up to `grace` seconds for exiting children under `uid`, returning any survivors."""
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
    """SIGKILL every live process owned by `uid` and wait until none remain."""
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
    raise EvaluationError(f"could not terminate all processes for uid {uid}")


def kill_all_submission_users(
    base_uid: int = 10001, worker_uids: tuple[int, ...] = ()
) -> None:
    """Terminate all processes owned by the build/CUA user and every deterministic worker UID."""
    uids = {base_uid, *worker_uids}
    for u in sorted(uids):
        kill_user(u)


def clean_user_temp(uid: int) -> None:
    """Remove leftover files/directories owned by `uid` in /tmp, /var/tmp, and /dev/shm."""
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


def chown_tree(root: str | os.PathLike, uid: int, gid: int) -> None:
    """Recursively chown `root` without following symlinks."""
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


def netns_works(uid: int) -> bool:
    """Return True if `uid` can create an isolated unprivileged user+net namespace."""
    try:
        kw = (
            {"user": uid, "group": uid, "extra_groups": []} if os.geteuid() == 0 else {}
        )
        r = subprocess.run(
            [*NETNS, "true"], capture_output=True, timeout=20, check=False, **kw
        )
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def stage_nonet(dst_dir: Path | None = None) -> Path:
    """Copy nonet.py into a root-owned 0755 directory so unprivileged workers can run it."""
    d = dst_dir or Path(tempfile.mkdtemp(prefix="gimp-nonet_", dir="/tmp"))
    d.mkdir(parents=True, exist_ok=True)
    os.chmod(d, 0o755)
    p = d / "nonet.py"
    shutil.copyfile(Path(__file__).with_name("nonet.py"), p)
    os.chmod(p, 0o644)
    return p


def nonet_works(uid: int) -> bool:
    """Return True if the seccomp network-blocking wrapper succeeds for `uid`."""
    d = Path(tempfile.mkdtemp(prefix="gimp-nonet-probe_", dir="/tmp"))
    try:
        script = stage_nonet(d)
        kw = (
            {"user": uid, "group": uid, "extra_groups": []} if os.geteuid() == 0 else {}
        )
        r = subprocess.run(
            [SYSTEM_PYTHON, "-I", str(script), "true"],
            capture_output=True,
            timeout=20,
            check=False,
            **kw,
        )
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False
    finally:
        shutil.rmtree(d, ignore_errors=True)


def block_network(uids: tuple[int, ...]) -> dict[str, bool]:
    """Verify/apply network containment for submission UIDs (iptables + netns + seccomp nonet)."""
    blocked: dict[str, bool] = {}
    for tool in ("iptables", "ip6tables"):
        ok_all = True
        for uid in uids:
            try:
                chk = subprocess.run(
                    [
                        tool,
                        "-C",
                        "OUTPUT",
                        "!",
                        "-o",
                        "lo",
                        "-m",
                        "owner",
                        "--uid-owner",
                        str(uid),
                        "-j",
                        "REJECT",
                    ],
                    capture_output=True,
                    check=False,
                )
                if chk.returncode != 0:
                    add = subprocess.run(
                        [
                            tool,
                            "-A",
                            "OUTPUT",
                            "!",
                            "-o",
                            "lo",
                            "-m",
                            "owner",
                            "--uid-owner",
                            str(uid),
                            "-j",
                            "REJECT",
                        ],
                        capture_output=True,
                        check=False,
                    )
                    if add.returncode != 0:
                        ok_all = False
            except FileNotFoundError:
                ok_all = False
        blocked[tool] = ok_all
    probe_uid = uids[0] if uids else 10001
    blocked["netns"] = netns_works(probe_uid)
    blocked["nonet"] = nonet_works(probe_uid)
    return blocked
