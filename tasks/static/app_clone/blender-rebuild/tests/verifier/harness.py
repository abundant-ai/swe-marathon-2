"""Process, isolation, and scratch-directory housekeeping shared across checks."""
from __future__ import annotations

import os
import shutil
import signal
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any

SHARED = ["/work", "/tmp/case-homes", "/tmp/.X11-unix"]
NETNS = ["unshare", "--user", "--map-current-user", "--net", "--"]
_STAGE_TREE_ENV = "_VERIFIER_STAGE_TREE_ID"


def _create_stage_cgroup(token: str) -> Path | None:
    """Create a dedicated cgroup v2 directory for a stage when the hierarchy is writable."""
    try:
        self_cg = Path("/proc/self/cgroup").read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None
    rel = ""
    for line in self_cg.splitlines():
        if line.startswith("0::"):
            rel = line[3:].strip().lstrip("/")
            break
    root = Path("/sys/fs/cgroup")
    if not (root / "cgroup.controllers").is_file():
        return None
    parent = (root / rel) if rel else root
    cand = parent / f"verifier-stage-{os.getpid()}-{token[:12]}"
    try:
        cand.mkdir(exist_ok=False)
        return cand
    except OSError:
        return None


def _pids_matching_stage_token(token: str) -> set[int]:
    """Find live processes carrying `token` in their environment (catches setsid descendants)."""
    found: set[int] = set()
    proc_root = Path("/proc")
    if not proc_root.is_dir():
        return found
    needle = f"{_STAGE_TREE_ENV}={token}".encode("utf-8")
    my_pid = os.getpid()
    for entry in proc_root.iterdir():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        if pid == my_pid:
            continue
        try:
            env_bytes = (entry / "environ").read_bytes()
        except OSError:
            continue
        if needle in env_bytes:
            found.add(pid)
    return found


def _read_cgroup_pids(cg_dir: Path | None) -> set[int]:
    if cg_dir is None:
        return set()
    try:
        text = (cg_dir / "cgroup.procs").read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return set()
    out: set[int] = set()
    for ln in text.splitlines():
        ln = ln.strip()
        if ln.isdigit():
            out.add(int(ln))
    return out


def _terminate_stage_tree(proc: subprocess.Popen[Any], cg_dir: Path | None, token: str) -> None:
    """Terminate and reap all descendants of a supervised stage process with bounded waits."""
    my_pid = os.getpid()
    for sig, wait_s in ((signal.SIGTERM, 1.5), (signal.SIGKILL, 2.0)):
        if sig == signal.SIGKILL and cg_dir is not None:
            kill_file = cg_dir / "cgroup.kill"
            if kill_file.is_file():
                try:
                    kill_file.write_text("1", encoding="utf-8")
                except OSError:
                    pass
        try:
            os.killpg(proc.pid, sig)
        except ProcessLookupError:
            pass
        except OSError:
            try:
                proc.send_signal(sig)
            except OSError:
                pass
        targets = (_read_cgroup_pids(cg_dir) | _pids_matching_stage_token(token)) - {my_pid}
        for pid in targets:
            try:
                os.kill(pid, sig)
            except OSError:
                pass
        deadline = time.monotonic() + wait_s
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                remaining = (_read_cgroup_pids(cg_dir) | _pids_matching_stage_token(token)) - {my_pid}
                if not remaining:
                    break
            time.sleep(0.05)
        if proc.poll() is not None and not ((_read_cgroup_pids(cg_dir) | _pids_matching_stage_token(token)) - {my_pid}):
            break
    try:
        proc.wait(timeout=3.0)
    except subprocess.TimeoutExpired:
        try:
            proc.kill()
            proc.wait(timeout=1.0)
        except OSError:
            pass
    if cg_dir is not None:
        try:
            cg_dir.rmdir()
        except OSError:
            pass


def run_stage_supervised(
    cmd: list[str],
    *,
    timeout: float,
    stdout: Any = None,
    stderr: Any = None,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[Any]:
    """Run a verification stage inside an isolated process tree and reap all descendants on exit or timeout."""
    token = uuid.uuid4().hex
    cg_dir = _create_stage_cgroup(token)
    child_env = dict(os.environ if env is None else env)
    child_env[_STAGE_TREE_ENV] = token

    def _preexec() -> None:
        os.setsid()
        if cg_dir is not None:
            try:
                (cg_dir / "cgroup.procs").write_text(f"{os.getpid()}\n", encoding="utf-8")
            except OSError:
                pass

    proc = subprocess.Popen(
        cmd,
        stdout=stdout,
        stderr=stderr,
        env=child_env,
        preexec_fn=_preexec,
    )
    try:
        rc = proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        _terminate_stage_tree(proc, cg_dir, token)
        raise exc
    finally:
        _terminate_stage_tree(proc, cg_dir, token)
    return subprocess.CompletedProcess(cmd, rc)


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
