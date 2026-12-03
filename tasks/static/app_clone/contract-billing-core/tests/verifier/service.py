"""Run the submitted service as an unprivileged user and talk to it over HTTP.

Every request ends by its own 30-second bound and by the check's absolute end, whichever comes first, however the
service answers (slowly, byte by byte, or not at all). The service's processes are capped together: their resident
memory is summed and the whole service is stopped past MEMORY_LIMIT, and the kernel's out-of-memory choice falls on
them, never on the check.
"""

from __future__ import annotations

import heapq
import http.client
import json
import os
import pwd
import shutil
import signal
import socket
import stat
import subprocess
import threading
import time
from pathlib import Path

RUN_AS, RUN_GROUP = "nobody", "nogroup"
PORT = 8000
REQUEST_SEC = 30  # the brief's bound on any request, a clock move included
START_SEC = 120  # the brief's bound on a (re)start answering its health route
ANSWER_LIMIT = 64 << 20
READ_CHUNK = 1 << 16
PROCESS_LIMIT = 1024  # processes and threads of the service's user, as the brief states
FILE_LIMIT = 8 << 30
MEMORY_LIMIT = (
    6 << 30
)  # resident memory of all the service's processes together, as the brief states
PAGE = os.sysconf("SC_PAGE_SIZE") if hasattr(os, "sysconf") else 4096


class NoAnswer(Exception):
    pass


def free(port: int) -> bool:
    with socket.socket() as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


def user_pids(uid: int) -> list[int]:
    out = []
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            if os.stat(f"/proc/{entry}").st_uid == uid:
                out.append(int(entry))
        except OSError:
            continue
    return out


def resident(pids: list[int]) -> int:
    total = 0
    for pid in pids:
        try:
            with open(f"/proc/{pid}/statm", "rb") as handle:
                total += int(handle.read().split()[1]) * PAGE
        except (OSError, ValueError, IndexError):
            continue
    return total


def end_user_processes(uid: int, seconds: float = 10.0) -> None:
    """SIGKILL every process of `uid`, repeatedly, until none is left or `seconds` pass."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        pids = user_pids(uid)
        if not pids:
            return
        for pid in pids:
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
        time.sleep(0.05)


def copy_tree(source: Path, target: Path) -> list[str]:
    """Copy directories, regular files and links (as links) from `source`; anything else is left out and named."""
    left_out = []
    target.mkdir(parents=True)
    folders = [(source, target)]
    while folders:
        here, there = folders.pop()
        with os.scandir(here) as listing:
            entries = sorted(listing, key=lambda e: e.name)
        for entry in entries:
            info = entry.stat(follow_symlinks=False)
            dest = there / entry.name
            if stat.S_ISLNK(info.st_mode):
                os.symlink(os.readlink(entry.path), dest)
            elif stat.S_ISDIR(info.st_mode):
                dest.mkdir()
                folders.append((Path(entry.path), dest))
            elif stat.S_ISREG(info.st_mode):
                shutil.copyfile(entry.path, dest, follow_symlinks=False)
                dest.chmod(info.st_mode & 0o777)
            elif len(left_out) < 20:
                left_out.append(os.path.relpath(entry.path, source))
    return left_out


class Service:
    """The candidate's service: a copy of its tree it cannot change, and a data directory it owns."""

    def __init__(self, source: Path, work: Path, until: float):
        self.until = until  # monotonic instant after which no request is made
        self.uid = pwd.getpwnam(RUN_AS).pw_uid
        self.gid = pwd.getpwnam(RUN_AS).pw_gid
        self.root = work / "server"
        self.data = work / "data"
        self.log = work / "service.log"
        if self.root.exists():
            shutil.rmtree(self.root)
        self.left_out = copy_tree(source, self.root)
        for path in [self.root, *self.root.rglob("*")]:
            try:
                os.lchown(path, 0, 0)
                if not path.is_symlink():
                    mode = path.stat().st_mode
                    path.chmod(
                        (mode | 0o444 | (0o111 if mode & 0o111 or path.is_dir() else 0))
                        & 0o755
                    )
            except OSError:
                continue
        self.data.mkdir(parents=True, exist_ok=True)
        os.chown(self.data, self.uid, self.gid)
        self.data.chmod(0o700)
        self.proc: subprocess.Popen | None = None
        self.starts = 0
        self.memory_stops = 0
        self.lock = threading.Lock()
        threading.Thread(target=self.watch_memory, daemon=True).start()

    def left(self) -> float:
        return self.until - time.monotonic()

    def watch_memory(self) -> None:
        while True:
            time.sleep(0.5)
            pids = user_pids(self.uid)
            if pids and resident(pids) > MEMORY_LIMIT:
                self.memory_stops += 1
                end_user_processes(self.uid, 5.0)

    def start(self) -> bool:
        """Start the service and wait for its health route; False when it never answers within START_SEC."""
        self.stop()
        self.starts += 1
        script = self.root / "start.sh"
        if not script.is_file() or self.left() <= 0:
            return False
        env = {
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "HOME": str(self.data),
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
            "PORT": str(PORT),
            "MH_DATA_DIR": str(self.data),
        }
        command = [
            "/usr/bin/prlimit",
            f"--nproc={PROCESS_LIMIT}",
            f"--fsize={FILE_LIMIT}",
            "--",
            "/bin/sh",
            "-c",
            'echo 1000 > /proc/self/oom_score_adj; exec "$@"',
            "service",
            "/usr/bin/setpriv",
            "--reuid",
            RUN_AS,
            "--regid",
            RUN_GROUP,
            "--clear-groups",
            "--no-new-privs",
            "/bin/sh",
            str(script),
        ]
        with open(self.log, "ab") as out:
            self.proc = subprocess.Popen(
                command,
                cwd=self.root,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=out,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        deadline = min(time.monotonic() + START_SEC, self.until)
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                return False
            try:
                if self.request("GET", "/_ops/health", timeout=3)[0] == 200:
                    return True
            except NoAnswer:
                pass
            time.sleep(0.25)
        return False

    def stop(self) -> None:
        if self.proc is not None:
            try:
                os.killpg(self.proc.pid, signal.SIGKILL)
            except OSError:
                pass
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                pass
        end_user_processes(self.uid)
        deadline = time.monotonic() + 30
        while not free(PORT) and time.monotonic() < deadline:
            time.sleep(0.1)
        self.proc = None

    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    # HTTP -------------------------------------------------------------------------------------------------------
    def request(
        self,
        method: str,
        path: str,
        body=None,
        key: str | None = None,
        timeout: float = REQUEST_SEC,
        raw: bytes | None = None,
    ):
        """(status, parsed JSON or None). Raises NoAnswer when nothing usable comes back in time."""
        started = time.monotonic()
        end = min(started + timeout, self.until)
        if end <= started:
            raise NoAnswer("the check's time is over")
        data = (
            raw
            if raw is not None
            else (json.dumps(body).encode() if body is not None else None)
        )
        headers = {"Content-Type": "application/json", "Connection": "close"}
        if key is not None:
            headers["Authorization"] = f"Bearer {key}"
        conn = http.client.HTTPConnection("127.0.0.1", PORT, timeout=end - started)
        ticket = None
        try:
            conn.connect()
            ticket = REAPER.add(conn.sock, end)
            conn.request(method, path, body=data, headers=headers)
            answer = conn.getresponse()
            payload = read_body(answer, end)
        except (OSError, http.client.HTTPException, ValueError) as exc:
            raise NoAnswer(str(exc)) from None
        finally:
            if ticket is not None:
                REAPER.done(ticket)
            conn.close()
        if payload is None:
            return answer.status, None
        try:
            parsed = json.loads(payload.decode("utf-8"))
        except (UnicodeDecodeError, ValueError, RecursionError):
            parsed = None
        return answer.status, parsed


def remaining(end: float) -> float:
    left = end - time.monotonic()
    if left <= 0:
        raise NoAnswer("too slow")
    return left


def read_body(answer: http.client.HTTPResponse, end: float) -> bytes | None:
    """The answer's bytes, read in chunks while time is left before `end`; None past ANSWER_LIMIT."""
    parts, size = [], 0
    try:
        while True:
            remaining(end)
            chunk = answer.read(READ_CHUNK)
            if not chunk:
                break
            size += len(chunk)
            if size > ANSWER_LIMIT:
                return None
            parts.append(chunk)
        remaining(end)
    finally:
        answer.close()
    return b"".join(parts)


class Reaper:
    """Shuts down the socket of any request still open at its end, so no wait on the service outlasts it."""

    def __init__(self):
        self.cond = threading.Condition()
        self.heap: list[tuple[float, int, socket.socket]] = []
        self.live: set[int] = set()
        self.seq = 0
        threading.Thread(target=self.run, daemon=True).start()

    def add(self, sock: socket.socket, end: float) -> int:
        with self.cond:
            self.seq += 1
            heapq.heappush(self.heap, (end, self.seq, sock))
            self.live.add(self.seq)
            self.cond.notify()
            return self.seq

    def done(self, ticket: int) -> None:
        with self.cond:
            self.live.discard(ticket)

    def run(self) -> None:
        while True:
            with self.cond:
                while not self.heap:
                    self.cond.wait()
                end, ticket, sock = self.heap[0]
                wait = end - time.monotonic()
                if wait > 0:
                    self.cond.wait(wait)
                    continue
                heapq.heappop(self.heap)
                expired = ticket in self.live
                self.live.discard(ticket)
            if expired:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass


REAPER = Reaper()
