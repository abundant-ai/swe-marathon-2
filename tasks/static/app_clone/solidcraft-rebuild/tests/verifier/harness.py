"""Process, network-namespace, and folder housekeeping shared by checks (run as root)."""
from __future__ import annotations

import functools
import os
import platform
import shutil
import subprocess
import time
from pathlib import Path

SHARED = ["/work", "/tmp/case-homes", "/tmp/solidcraft-inputs", "/tmp/solidcraft-png-cmp", "/tmp/.X11-unix"]
NETNS = [
    "unshare",
    "--user",
    "--map-root-user",
    "--net",
    "--",
    "sh",
    "-c",
    '(/usr/sbin/ip link set lo up || /sbin/ip link set lo up || ip link set lo up) 2>/dev/null || true; exec "$@"',
    "--",
]


def processors() -> int:
    n = len(os.sched_getaffinity(0))
    try:
        with open("/sys/fs/cgroup/cpu.max") as fh:
            quota, period = fh.read().split()
        if quota != "max":
            n = min(n, max(1, int(quota) // int(period)))
    except (OSError, ValueError):
        pass
    return n


def kill_user(uid: int, *, wait_s: float = 5.0) -> None:
    """Force-terminate every process belonging to uid and wait until none remain."""
    deadline = time.monotonic() + max(0.2, wait_s)
    while True:
        r = subprocess.run(["pkill", "-KILL", "-u", str(uid)], check=False)
        chk = subprocess.run(
            ["pgrep", "-u", str(uid)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        if chk.returncode != 0:
            if r.returncode == 0:
                time.sleep(0.05)
            return
        if time.monotonic() >= deadline:
            return
        time.sleep(0.05)


def clean_world_tmp() -> None:
    """Remove all non-root files from shared sticky directories (/tmp, /var/tmp, /dev/shm)."""
    for d in ("/tmp", "/var/tmp", "/dev/shm"):
        p = Path(d)
        if not p.is_dir():
            continue
        for entry in list(p.iterdir()):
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


def reset_shared_paths(run: Path, uids: tuple[int, ...]) -> None:
    """Remove grader scratch folders before and after grading so workers cannot pre-plant links."""
    for u in uids:
        kill_user(u)
    clean_world_tmp()
    for d in [run, *map(Path, SHARED)]:
        if d.is_symlink() or d.is_file():
            d.unlink()
        elif d.exists():
            shutil.rmtree(d)
    for n in range(100, 220):
        Path(f"/tmp/.X{n}-lock").unlink(missing_ok=True)
    run.mkdir(mode=0o700, parents=True)
    os.chown(run, 0, 0)
    os.chmod(run, 0o700)
    x = Path("/tmp/.X11-unix")
    x.mkdir(exist_ok=True)
    os.chown(x, 0, 0)
    os.chmod(x, 0o1777)


def setarch_prefix() -> list[str]:
    """Return ['setarch', arch, '-R'] if personality(ADDR_NO_RANDOMIZE) is permitted, else []."""
    arch = platform.machine()
    cmd = ["setarch", arch, "-R"]
    try:
        r = subprocess.run([*cmd, "true"], capture_output=True, timeout=10, check=False)
        if r.returncode == 0:
            return cmd
    except (OSError, subprocess.SubprocessError):
        pass
    return []


@functools.lru_cache(maxsize=8)
def prlimit_as_prefix(as_bytes: int) -> list[str]:
    """Return ['prlimit', '--as=<bytes>', '--'] if supported by this platform, else []."""
    if as_bytes <= 0 or shutil.which("prlimit") is None:
        return []
    cmd = ["prlimit", f"--as={int(as_bytes)}", "--"]
    try:
        r = subprocess.run([*cmd, "true"], capture_output=True, timeout=10, check=False)
        if r.returncode == 0:
            return cmd
    except (OSError, subprocess.SubprocessError):
        pass
    return []


def _read_status_rss_bytes(pid_dir: Path) -> int:
    try:
        for line in (pid_dir / "status").read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.startswith("VmRSS:"):
                parts = line.split()
                if len(parts) >= 2:
                    return int(parts[1]) * 1024
                return 0
    except (OSError, ValueError):
        pass
    return 0


def uid_rss_bytes(uid: int) -> int:
    """Return total resident memory (bytes) across all Linux /proc processes owned by uid."""
    proc_root = Path("/proc")
    if not proc_root.is_dir():
        return 0
    total = 0
    try:
        entries = list(proc_root.iterdir())
    except OSError:
        return 0
    for entry in entries:
        if not entry.name.isdigit():
            continue
        try:
            if entry.stat().st_uid != uid:
                continue
        except OSError:
            continue
        total += _read_status_rss_bytes(entry)
    return total


def proc_rss_bytes(pid: int) -> int:
    """Return resident memory (bytes) for a single Linux /proc PID (0 if unavailable)."""
    return _read_status_rss_bytes(Path("/proc") / str(pid))


def netns_works(uid: int) -> bool:
    """Whether uid can enter an isolated network namespace with loopback up and no external interfaces."""
    try:
        r = subprocess.run(
            [*NETNS, "python3", "-c", "import socket; s=socket.socket(); s.bind(('127.0.0.1', 0)); s.close()"],
            capture_output=True,
            user=uid,
            group=uid,
            extra_groups=[],
            timeout=20,
            check=False,
        )
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def block_network(uid: int) -> dict[str, bool]:
    """Apply iptables where permitted and record whether unprivileged netns isolation works."""
    blocked: dict[str, bool] = {}
    for tool in ("iptables", "ip6tables"):
        try:
            r = subprocess.run(
                [tool, "-A", "OUTPUT", "!", "-o", "lo", "-m", "owner", "--uid-owner", str(uid), "-j", "REJECT"],
                capture_output=True,
                text=True,
                check=False,
            )
            blocked[tool] = r.returncode == 0
        except FileNotFoundError:
            blocked[tool] = False
    blocked["netns"] = netns_works(uid)
    return blocked
