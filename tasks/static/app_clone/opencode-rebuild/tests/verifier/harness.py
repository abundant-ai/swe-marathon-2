"""Process, network-isolation, and scratch-directory housekeeping helpers.

All helpers in this module are invoked by root inside the separate verifier
container to isolate unprivileged candidate build and execution processes.
"""
from __future__ import annotations

import os
import platform
import shutil
import subprocess
import time
from pathlib import Path

SHARED_DIRS: tuple[str, ...] = ("/work", "/tmp/case-homes", "/tmp/.X11-unix")
NETNS_CMD: tuple[str, ...] = ("unshare", "--user", "--map-current-user", "--net", "--")
SUB_WORKER_UIDS: tuple[int, ...] = (10001, 10003, 10004, 10005)


def processors() -> int:
    """Return the effective CPU count respecting process affinity and cgroup v2 quota.

    Called by verify.py when configuring worker concurrency for case grading.

    Returns:
        Positive integer count of available logical CPUs (at least 1).
    """
    n = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else (os.cpu_count() or 1)
    try:
        with open("/sys/fs/cgroup/cpu.max", encoding="utf-8") as fh:
            quota, period = fh.read().split()
        if quota != "max":
            n = min(n, max(1, int(quota) // int(period)))
    except (OSError, ValueError):
        pass
    return max(1, n)


def kill_user(uid: int) -> None:
    """Send SIGKILL to every running process owned by the given numeric UID.

    Called before and after build, case, and CUA stages so background daemons
    started by a submission cannot outlive a run or interfere across cases.

    Args:
        uid: Unprivileged numeric user ID whose processes should be terminated.
    """
    r = subprocess.run(["pkill", "-KILL", "-u", str(uid)], check=False, capture_output=True)
    if r.returncode == 0:
        time.sleep(0.3)


def kill_all_submission_users() -> None:
    """Terminate all processes belonging to every configured submission worker UID."""
    for uid in SUB_WORKER_UIDS:
        kill_user(uid)


def clean_world_tmp() -> None:
    """Delete all non-root files and directories from /tmp, /var/tmp, and /dev/shm.

    Prevents a submission from leaving pre-planted symlinks, FIFOs, or cached
    state in world-writable sticky directories between build and grading stages.
    """
    for directory in ("/tmp", "/var/tmp", "/dev/shm"):
        root = Path(directory)
        if not root.is_dir():
            continue
        for entry in list(root.iterdir()):
            if entry.name == ".X11-unix":
                continue
            try:
                if entry.lstat().st_uid == 0:
                    continue
                if entry.is_symlink() or not entry.is_dir():
                    entry.unlink(missing_ok=True)
                else:
                    shutil.rmtree(entry, ignore_errors=True)
            except OSError:
                pass


def reset_shared_paths(run: Path, uid: int) -> None:
    """Wipe and recreate verifier scratch directories owned strictly by root.

    Args:
        run: Root-only scratch directory for gold outputs (/run/verifier).
        uid: Primary submission UID to kill before cleaning shared paths.
    """
    kill_all_submission_users()
    kill_user(uid)
    clean_world_tmp()
    for path in (run, *(Path(p) for p in SHARED_DIRS)):
        if path.is_symlink() or path.is_file():
            path.unlink()
        elif path.exists():
            shutil.rmtree(path)
    for display_num in range(100, 200):
        Path(f"/tmp/.X{display_num}-lock").unlink(missing_ok=True)
    run.mkdir(mode=0o700, parents=True)
    os.chown(run, 0, 0)
    os.chmod(run, 0o700)
    x11 = Path("/tmp/.X11-unix")
    x11.mkdir(parents=True, exist_ok=True)
    os.chmod(x11, 0o1777)


def setarch_prefix() -> list[str]:
    """Return ['setarch', arch, '-R'] if disabling ASLR is permitted, else []."""
    arch = platform.machine()
    cmd = ["setarch", arch, "-R"]
    try:
        r = subprocess.run([*cmd, "true"], capture_output=True, timeout=10, check=False)
        if r.returncode == 0:
            return cmd
    except (OSError, subprocess.SubprocessError):
        pass
    return []


def netns_works(uid: int) -> bool:
    """Return True if unprivileged user+network namespace unshare succeeds for uid.

    Args:
        uid: Unprivileged numeric UID to test with unshare --user --net.

    Returns:
        True when unshare succeeds cleanly, False if kernel/seccomp forbids it.
    """
    try:
        r = subprocess.run(
            [*NETNS_CMD, "true"],
            capture_output=True,
            user=uid,
            group=uid,
            extra_groups=[],
            timeout=15,
            check=False,
        )
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def block_external_network(uids: tuple[int, ...] = SUB_WORKER_UIDS) -> dict[str, bool]:
    """Install iptables/ip6tables rules blocking all non-loopback egress for submission UIDs.

    Loopback (127.0.0.1 / ::1 on lo) remains permitted so submissions can reach
    per-case loopback mock LLM and MCP servers while external network access
    (including api.anthropic.com used by the CUA judge) is rejected.

    Args:
        uids: Tuple of numeric UIDs whose non-loopback egress should be blocked.

    Returns:
        Dictionary recording whether iptables, ip6tables, and unprivileged netns succeeded.
    """
    status: dict[str, bool] = {"iptables": False, "ip6tables": False, "netns": False}
    for tool in ("iptables", "ip6tables"):
        ok_all = True
        for uid in uids:
            try:
                check_cmd = [tool, "-C", "OUTPUT", "!", "-o", "lo", "-m", "owner", "--uid-owner", str(uid), "-j", "REJECT"]
                if subprocess.run(check_cmd, capture_output=True, check=False).returncode == 0:
                    continue
                add_cmd = [tool, "-A", "OUTPUT", "!", "-o", "lo", "-m", "owner", "--uid-owner", str(uid), "-j", "REJECT"]
                r = subprocess.run(add_cmd, capture_output=True, text=True, check=False)
                if r.returncode != 0:
                    ok_all = False
            except FileNotFoundError:
                ok_all = False
        status[tool] = ok_all
    if uids:
        status["netns"] = netns_works(uids[0])
    return status
