"""Run a migration agent on one service the way the rollout does.

The agent runs as an unprivileged slot user in a fresh copy of the 2.x service, with a private
TMPDIR and HOME, a metered key for the model server, and the PR quota: CPU time of the agent and
everything it starts, memory, processes, disk, and a wall-clock limit. When it ends, every process
of the slot user is killed and every file the slot user owns in shared scratch places is removed,
so nothing carries over to the next service.

CPU time is sampled twice a second over every process the slot user has had during the run,
including processes that have since exited (up to their last sample), and each process also has
its own CPU limit. A process that lives less than half a second between samples is not counted,
so the wall clock is the bound that always holds.
"""

from __future__ import annotations

import grp
import json
import os
import pwd
import resource
import secrets
import shutil
import stat
import subprocess
import time
from collections.abc import Callable
from pathlib import Path

import lane_processes

GRADE = Path("/var/lib/grade")
KEYS = GRADE / "keys"
SHARED_SCRATCH = ("/tmp", "/var/tmp", "/dev/shm")
CLOCK_TICKS = os.sysconf("SC_CLK_TCK")


def _uid(user: str) -> int:
    return pwd.getpwnam(user).pw_uid


def _procs(uid: int) -> list[int]:
    return lane_processes.groups(uid)


class CpuMeter:
    """CPU seconds of every process of one user seen during a run, exited ones included."""

    def __init__(self, uid: int):
        self.uid = uid
        self.seen: dict[tuple[int, str], int] = {}

    def sample(self) -> float:
        for pid in _procs(self.uid):
            try:
                with open(
                    f"/proc/{pid}/stat", encoding="ascii", errors="replace"
                ) as handle:
                    fields = handle.read().rsplit(")", 1)[1].split()
                ticks = int(fields[11]) + int(fields[12])
                key = (pid, fields[19])  # pid and start time: a reused pid is new
            except (FileNotFoundError, ProcessLookupError):
                continue
            self.seen[key] = max(self.seen.get(key, 0), ticks)
        return sum(self.seen.values()) / CLOCK_TICKS


def kill_all(uid: int) -> None:
    lane_processes.clear(uid)


def disk_bytes(root: Path) -> int:
    total = 0
    for dirpath, _dirs, files in os.walk(root):
        for name in files:
            try:
                total += os.lstat(os.path.join(dirpath, name)).st_size
            except OSError:
                pass
    return total


def scrub(uid: int) -> None:
    def walk_error(exc):
        if not isinstance(exc, (FileNotFoundError, NotADirectoryError)):
            raise exc

    for top in SHARED_SCRATCH:
        for dirpath, dirnames, filenames in os.walk(
            top, topdown=False, onerror=walk_error
        ):
            for name in filenames + dirnames:
                path = os.path.join(dirpath, name)
                try:
                    info = os.lstat(path)
                    if info.st_uid != uid:
                        continue
                    if stat.S_ISDIR(info.st_mode):
                        os.rmdir(path)
                    else:
                        os.unlink(path)
                except (FileNotFoundError, NotADirectoryError):
                    continue


def _limits(user: str, quota: dict):
    entry = pwd.getpwnam(user)
    agents_gid = grp.getgrnam("agents").gr_gid

    def setup():
        os.setsid()
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        resource.setrlimit(
            resource.RLIMIT_AS, (quota["memory_bytes"], quota["memory_bytes"])
        )
        resource.setrlimit(
            resource.RLIMIT_NPROC, (quota["processes"], quota["processes"])
        )
        resource.setrlimit(
            resource.RLIMIT_FSIZE, (quota["disk_bytes"], quota["disk_bytes"])
        )
        cpu = int(quota["cpu_seconds"]) + 5
        resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu))
        os.setgroups([agents_gid])
        os.setgid(entry.pw_gid)
        os.setuid(entry.pw_uid)
        os.umask(0o077)

    return setup


def migrate(
    agent_dir: Path,
    service: Path,
    user: str,
    slot: int,
    quota: dict,
    run_id: str,
    deadline: float | None = None,
    share_used: Callable[[], bool] | None = None,
) -> dict:
    """Run the agent on a copy of `service`. Returns the patch text and what happened.
    `deadline` (a time.monotonic() value) ends the run early when the grade's own time is up;
    `share_used`, when given, ends it once the agent's runs have used their stated share of the
    rollout's wall clock."""
    uid = _uid(user)
    entry = pwd.getpwnam(user)
    kill_all(uid)
    scrub(uid)
    run = GRADE / "runs" / run_id
    if run.exists():
        shutil.rmtree(run)
    run.mkdir(parents=True)
    repo, home, tmp = run / "repo", run / "home", run / "tmp"
    shutil.copytree(service, repo, symlinks=False)
    home.mkdir()
    tmp.mkdir()
    for dirpath, dirnames, filenames in os.walk(run):
        for name in [*dirnames, *filenames, "."]:
            os.chown(os.path.join(dirpath, name), entry.pw_uid, entry.pw_gid)
    os.chmod(run, 0o700)
    key = f"pr-{secrets.token_hex(16)}"
    KEYS.mkdir(parents=True, exist_ok=True)
    (KEYS / f"{key}.json").write_text(json.dumps({**quota["model"], "slot": slot}))
    out = run / "pr.diff"
    env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "TZ": "UTC",
        "HOME": str(home),
        "TMPDIR": str(tmp),
        "PYTHONHASHSEED": "0",
        "SOURCE_DATE_EPOCH": "1772884800",
        "WHARFLINE_MODEL_URL": "http://127.0.0.1:8000/v1",
        "WHARFLINE_MODEL_KEY": key,
    }
    cmd = [
        "/usr/local/bin/python3",
        str(agent_dir / "agent"),
        "migrate",
        "--repo",
        str(repo),
        "--out",
        str(out),
    ]
    started = time.time()
    clock = time.monotonic()
    meter = CpuMeter(uid)
    proc = None
    try:
        with open(run / "agent.log", "wb") as log:
            proc = subprocess.Popen(
                cmd,
                cwd=str(agent_dir),
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                preexec_fn=_limits(user, quota),  # noqa: PLW1509 - limits and user, set before exec
            )
        stopped = None
        last_disk = 0.0
        while proc.poll() is None:
            time.sleep(0.5)
            elapsed = time.monotonic() - clock
            if elapsed > quota["wall_seconds"]:
                stopped = "wall clock"
            elif deadline is not None and time.monotonic() > deadline:
                stopped = "rollout time"
            elif share_used is not None and share_used():
                stopped = "fleet time"
            elif meter.sample() > quota["cpu_seconds"]:
                stopped = "cpu time"
            elif elapsed - last_disk > 5:
                last_disk = elapsed
                if disk_bytes(run) > quota["disk_bytes"]:
                    stopped = "disk"
            if stopped:
                break
    finally:
        try:
            (KEYS / f"{key}.json").unlink(missing_ok=True)
        finally:
            try:
                if proc is not None and proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=2)
            finally:
                kill_all(uid)
    seconds = round(time.time() - started, 1)
    patch = ""
    if stopped is None and out.is_file() and not out.is_symlink():
        size = out.stat().st_size
        if size <= 2_000_000:
            patch = out.read_bytes().decode("utf-8", errors="replace")
    try:
        with open(run / "agent.log", "rb") as handle:
            handle.seek(max(0, os.path.getsize(run / "agent.log") - 20_000))
            tail = handle.read().decode("utf-8", errors="replace")
    except OSError:
        tail = ""
    scrub(uid)
    shutil.rmtree(run)
    return {
        "patch": patch,
        "stopped": stopped,
        "exit": proc.returncode,
        "seconds": seconds,
        "key": key,
        "log": tail,
    }
