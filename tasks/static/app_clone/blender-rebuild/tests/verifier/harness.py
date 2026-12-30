"""Process, isolation, and scratch-directory housekeeping shared across checks."""
from __future__ import annotations

import os
import shutil
import subprocess
import time
from pathlib import Path

SHARED = ["/work", "/tmp/case-homes", "/tmp/.X11-unix"]
NETNS = ["unshare", "--user", "--map-current-user", "--net", "--"]


def processors() -> int:
    n = len(os.sched_getaffinity(0))
    try:
        quota, period = Path("/sys/fs/cgroup/cpu.max").read_text().split()
        if quota != "max":
            n = min(n, max(1, int(quota) // int(period)))
    except (OSError, ValueError):
        pass
    return n


def kill_user(uid: int) -> None:
    subprocess.run(["pkill", "-KILL", "-u", str(uid)], check=False)
    time.sleep(1)


def reset_shared_paths(run: Path, uid: int) -> None:
    kill_user(uid)
    for d in [run, *map(Path, SHARED)]:
        if d.is_symlink() or d.is_file():
            d.unlink()
        elif d.exists():
            shutil.rmtree(d)
    for n in range(100, 200):
        Path(f"/tmp/.X{n}-lock").unlink(missing_ok=True)
    run.mkdir(mode=0o700, parents=True)
    os.chown(run, 0, 0)
    os.chmod(run, 0o700)
    x = Path("/tmp/.X11-unix")
    x.mkdir()
    os.chmod(x, 0o1777)


def netns_works(uid: int) -> bool:
    try:
        r = subprocess.run(
            [*NETNS, "true"],
            check=False,
            capture_output=True,
            user=uid,
            group=uid,
            extra_groups=[],
            timeout=20,
        )
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def block_network(uid: int) -> dict[str, bool]:
    blocked: dict[str, bool] = {}
    for tool in ("iptables", "ip6tables"):
        try:
            r = subprocess.run(
                [tool, "-A", "OUTPUT", "!", "-o", "lo", "-m", "owner", "--uid-owner", str(uid), "-j", "REJECT"],
                check=False,
                capture_output=True,
                text=True,
            )
            blocked[tool] = r.returncode == 0
        except FileNotFoundError:
            blocked[tool] = False
    blocked["netns"] = netns_works(uid)
    return blocked
