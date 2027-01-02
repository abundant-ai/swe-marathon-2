"""Start the submitted server as an unprivileged user and replay the private sessions against it.

A session is one tenant's history: the requests a lender's systems sent, in order, with the status and the JSON
answer the reference service gave for each. Some answers are graded, each under one or more units, and a unit may
span several answers (a refusal one unit above a boundary and the acceptance exactly at it); a unit matches when every
part of an answer graded under it (`views.project`) equals the recorded one, identifiers compared by meaning
(`views.symbolize`). Some steps are gates: a loan's disbursement and every read of a loan. A unit whose steps require
gates counts only when each of those answers was right as a whole (`views.project` under the gate's view), so a
service that has the loan wrong earns nothing for what it answers about that loan afterwards. The reward is the share
of units matched in each theme, weighted by THEME_WEIGHTS. The unit counts are fixed, so a server that does not start,
dies, hangs or is too slow loses the units it did not answer and nothing else.

- Time: a request has REQUEST_SEC of wall clock and the whole replay DEADLINE_SEC; a request still running past
  either has its connection shut down. Sessions not played to the end by the deadline count as not matched.
- Order: every session is played once, WORKERS at a time, in a fixed shuffled order. A session with a planned
  restart runs with nothing beside it, at a fixed place spread through that order.
- Restarts: a server that has died, or has left its health check unanswered for HEALTH_SEC, is restarted before the
  next attempt, as often as needed while the deadline holds; after START_FAILURES starts in a row that never answer
  it is given up. Every start uses the same DATA_DIR.
- Second tries: a session in flight when the server stopped is played once more after the others, alone, on a clean
  slate, while the units they decide stay within RETRY_SHARE of all units; which sessions get one depends only on where
  they were interrupted, never on whether their answers were right. A second try decides only the units the first
  left unanswered. A wrong answer, or a request the live server left unanswered, is final.
- Planned restarts: after a step marked `restart` the server is stopped (SIGTERM, or SIGKILL straight after the
  answer) and started again on the same DATA_DIR, and the session goes on in the same tenant. Before any start but
  the first, what the server's user left outside DATA_DIR in the places it can write is removed.
- Answers: a body sent with any Content-Type but application/json matches nothing. An identifier a creation answer
  gives must be positive and larger than every earlier one of its kind in the session, or it is not taken.
- Nothing the server sends or does makes the check fail: a reply that is not HTTP, not JSON, too large or nested too
  deeply is an answer that matches nothing. The server runs as an unprivileged user under limits on threads, file
  size and memory, cannot write its own files, is the first process ended when memory runs out, writes its output
  into a pipe the checker reads, and is stopped for good, its remaining sessions failed, when the disk runs low.
"""

from __future__ import annotations

import collections
import contextlib
import grp
import gzip
import hashlib
import heapq
import http.client
import io
import json
import os
import pwd
import re
import select
import signal
import socket
import stat
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from urllib.parse import quote

from . import views

RUN_AS, RUN_GROUP = "nobody", "nogroup"
# threads the server's user may run at once: plenty for any server, too few to fill the process table. The count is per
# user across a shared kernel, so it is set well above what one server needs.
THREAD_LIMIT = 4096
FILE_LIMIT = 4 << 30  # bytes in any one file it writes
MEMORY_LIMIT = (
    6 << 30
)  # address space of each of its processes, on a machine with 8 GB; the same for the whole group in a cgroup
# Run as root before the drop: puts the server first in line for the OOM killer (the checker raises it again every
# GUARD_SEC, since without CAP_SYS_RESOURCE the server could lower it), and into its cgroup when there is one ($1, or -).
OOM_FIRST = [
    "sh",
    "-c",
    (
        '{ echo 1000 > /proc/self/oom_score_adj; } 2>/dev/null; [ "$1" = - ] || { echo $$ > "$1"; } 2>/dev/null; '
        'shift; exec "$@"'
    ),
    "sh",
]
LIMITS = [
    "prlimit",
    f"--nproc={THREAD_LIMIT}",
    f"--fsize={FILE_LIMIT}",
    f"--as={MEMORY_LIMIT}",
    "--",
]
# no_new_privs: executing a set-user-id or set-group-id file, or one with file capabilities, grants nothing
DROP = [
    "setpriv",
    "--reuid",
    RUN_AS,
    "--regid",
    RUN_GROUP,
    "--clear-groups",
    "--no-new-privs",
]
SANDBOX = OOM_FIRST + ["-"] + LIMITS + DROP
# where any user can create files, besides the root filesystem: swept before the second tries
SCRATCH = (
    "/tmp",
    "/var/tmp",
    "/dev/shm",
    "/dev/mqueue",
    "/run/lock",
    "/var/lock",
    "/run/shm",
)
PROC = "/proc"
START_SEC = 60
REQUEST_SEC = (
    30  # wall clock for one request; the reference answers each in well under a second
)
HEALTH_PROBE_SEC = 5  # the longest one health check waits while the server runs and its first answer is not due
# the whole replay; the step allows 6,000 s for everything, copying the tests in and the results out included
DEADLINE_SEC = 5400
HEALTH_SEC = 30  # how long a live server may leave its health check unanswered before it is restarted
STOP_SEC = (
    30  # how long a server stopped with SIGTERM may take to exit before it is killed
)
START_FAILURES = 3  # starts in a row that never answer before the server is given up
WORKERS = 8
RETRY_SHARE = 0.02  # the units second tries may decide, as a share of all units
RETRY_MARGIN_SEC = 300  # no clean slate and no second try with less time than this left
SWEEP_SEC = 120  # the longest the clean slate spends finding the server's files
ANSWER_LIMIT = 16 << 20  # bytes read of one answer
HEADER_ROOM = (
    8 << 20
)  # bytes allowed besides the answer itself: status line, headers, chunk sizes and trailers
JSON_LIMIT = ANSWER_LIMIT  # the answer size api-reference.md states; the longest recorded one is far shorter
LOG_KEEP = 1 << 20  # bytes of the server's output kept from its start and from its end
GUARD_SEC = 0.01  # how often the guard wakes: the server's memory is read every tick where one file reports it
OOM_EVERY = (
    5  # ticks between walks of /proc that raise the server's OOM priority (50 ms)
)
DISK_EVERY = 100  # ticks between checks of the free space (1 s)
DISK_RESERVE = 512 << 20  # free bytes below which the server is stopped for good
SERVER_MEMORY = (
    6 << 30
)  # memory the server may hold in all (MemoryMeter) before it is stopped for good
CGROUP_ROOT = "/sys/fs/cgroup"
MEMINFO_MACHINE = (
    16 << 30
)  # /proc/meminfo is taken for this machine's own only when it reports at most this much
BALLAST = 256 << 20  # set aside before the server starts and given back for the results
TENANT_ID = re.compile(r"[A-Za-z0-9_]{1,40}", re.ASCII)
PLACEHOLDER = re.compile(r"\{([A-Z][0-9]+)\}")
THEME_WEIGHTS = {
    "boundary": 0.40,  # requests at a money boundary of the loan's exact state, refused and accepted
    "refusal": 0.06,  # ordered refusals on routes, bodies, fields, values and status
    "command": 0.10,
    "setup": 0.02,  # health, tenant, charges, products, clients, holidays, business date: their answers
    "terms": 0.12,  # each loan read's installment terms
    "state": 0.20,  # each loan read's paid amounts, transactions, header and summary
    "delinquency": 0.10,
}
CHUNK_SIZE = re.compile(rb"[0-9A-Fa-f]{1,15}")
NOT_JSON, TOO_LARGE = {"__not_json__": True}, {"__too_large__": True}
LATE = "not played to the end before the time limit"
NO_ANSWER = "no answer from the server"
CRASHED = "the server stopped while the session was played"
DOWN = "server not running"
DISK = "the server was stopped when the disk ran low"
MEMORY = "the server was stopped when it held more than 6 GiB of memory"


class EvaluationError(Exception):
    """The check could not be carried out; no valid reward may be published."""


class NoAnswer(Exception):
    """No complete reply came: the server died, dropped the connection, sent something that is not HTTP or ran out of time."""


class AnswerTooLarge(Exception):
    """The server sent more than one answer may hold."""


class Clock:
    """The replay's time limits.

    A socket timeout starts again with every byte that arrives, so it cannot bound a request on its
    own: a watcher thread shuts down the socket of any request still running past its limit or past
    the deadline, which ends a read or a send that is waiting.
    """

    def __init__(self, seconds: float) -> None:
        self.deadline = time.monotonic() + seconds
        self.lock = threading.Lock()
        self.running: dict[int, tuple[http.client.HTTPConnection, float]] = {}
        self.done = threading.Event()
        self.watcher = threading.Thread(target=self._watch, daemon=True)
        self.watcher.start()

    def expired(self) -> bool:
        return time.monotonic() >= self.deadline

    def left(self) -> float:
        return self.deadline - time.monotonic()

    @contextlib.contextmanager
    def limit(
        self, connection: http.client.HTTPConnection, seconds: float
    ) -> Iterator[None]:
        """Bound what happens on `connection` inside this block by `seconds` and by the deadline: the watcher shuts the
        socket down at the end, and on a `WatchedConnection` every read of the answer stops there too."""
        end = min(time.monotonic() + seconds, self.deadline)
        if isinstance(connection, WatchedConnection):
            connection.end = end
        with self.lock:
            self.running[id(connection)] = (connection, end)
        try:
            yield
        finally:
            with self.lock:
                self.running.pop(id(connection), None)

    def _watch(self) -> None:
        while not self.done.wait(0.2):
            now = time.monotonic()
            with self.lock:
                for connection, end in self.running.values():
                    # http.client lets go of `connection.sock` once an answer will close the connection (Connection:
                    # close, HTTP/1.0, no length) and reads it through the answer: `watched` keeps the socket in reach
                    sock = getattr(connection, "watched", None) or connection.sock
                    if now >= end and sock is not None:
                        with contextlib.suppress(OSError):
                            sock.shutdown(socket.SHUT_RDWR)

    def stop(self) -> None:
        self.done.set()
        self.watcher.join(timeout=5)


# ------------------------------------------------------------------ reading answers


class Bounded(io.RawIOBase):
    """A socket's byte stream that refuses to yield more than `limit` bytes in all, or anything after `end` (a
    time.monotonic() value): every byte of an answer counts, its status line, headers, chunk sizes and trailers
    included, whatever its transfer encoding, and no drip of bytes, however framed, keeps a read going
    past its end."""

    def __init__(
        self,
        raw: io.RawIOBase,
        limit: int,
        sock: socket.socket | None = None,
        end: float = float("inf"),
    ) -> None:
        super().__init__()
        self.raw, self.left, self.sock, self.end = raw, limit, sock, end
        self.timeout = sock.gettimeout() if sock is not None else None

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: Any) -> int:
        if self.left <= 0:
            raise AnswerTooLarge()
        view = memoryview(buffer)[: self.left]
        if self.sock is None or self.end == float("inf"):
            count = self.raw.readinto(view) or 0
        else:
            remaining = self.end - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("the answer did not end in time")
            self.sock.settimeout(
                remaining if self.timeout is None else min(remaining, self.timeout)
            )
            try:
                count = self.raw.readinto(view) or 0
            finally:  # the connection's own timeout again, for whatever is sent on it next
                with contextlib.suppress(OSError):
                    self.sock.settimeout(self.timeout)
            if count == 0 and time.monotonic() >= self.end:
                # the watcher's shutdown at the end reads as the end of the stream: an answer cut there is not complete
                raise TimeoutError("the answer did not end in time")
        self.left -= count
        return count

    def close(self) -> None:
        with contextlib.suppress(OSError):
            self.raw.close()
        super().close()


class BoundedResponse(http.client.HTTPResponse):
    """http.client's response read through `Bounded`, with chunk sizes parsed strictly: a size that is negative, signed,
    prefixed or not hexadecimal is a broken answer, not a request to read to the end of the stream."""

    def __init__(
        self,
        sock: socket.socket,
        debuglevel: int = 0,
        method: str | None = None,
        url: str | None = None,
        *,
        limit: int = ANSWER_LIMIT + HEADER_ROOM,
        end: float = float("inf"),
    ) -> None:
        super().__init__(sock, debuglevel, method, url)
        self.fp.close()  # the reader the base class made; nothing has been read from it yet
        self.fp = io.BufferedReader(
            Bounded(sock.makefile("rb", buffering=0), limit, sock, end), 1 << 16
        )

    def _read_next_chunk_size(self) -> int:
        line = self.fp.readline(http.client._MAXLINE + 1)  # type: ignore[attr-defined]
        if len(line) > http.client._MAXLINE:  # type: ignore[attr-defined]
            raise http.client.LineTooLong("chunk size")
        size = line.split(b";", 1)[0].strip(b" \t\r\n")
        if not CHUNK_SIZE.fullmatch(size):
            raise ValueError(
                "not a chunk size"
            )  # http.client turns this into IncompleteRead
        return int(size, 16)


class WatchedConnection(http.client.HTTPConnection):
    """A connection whose socket the watcher can always shut down (`watched`, which http.client never lets go of), and
    whose answers are read through `BoundedResponse`, up to `limit` bytes and no later than `end`."""

    def __init__(
        self, port: int, timeout: float, limit: int = ANSWER_LIMIT + HEADER_ROOM
    ) -> None:
        super().__init__("127.0.0.1", port, timeout=timeout)
        self.limit, self.end = limit, float("inf")
        self.watched: socket.socket | None = None
        self.response_class = lambda sock, *args, **options: BoundedResponse(
            sock, *args, limit=self.limit, end=self.end, **options
        )

    def connect(self) -> None:
        super().connect()
        self.watched = self.sock


def connect(
    port: int, timeout: float, limit: int = ANSWER_LIMIT + HEADER_ROOM
) -> WatchedConnection:
    return WatchedConnection(port, timeout, limit)


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def healthy(port: int, clock: Clock, seconds: float = HEALTH_PROBE_SEC) -> bool:
    """Whether the server answers GET /api/health with 200 within `seconds`; any other reply, or none, is no."""
    connection = connect(port, seconds, 1 << 20)
    try:
        with clock.limit(connection, seconds):
            connection.request("GET", "/api/health")
            response = connection.getresponse()
            response.read(1_000_000)
            return response.status == 200
    except Exception:  # noqa: BLE001 - whatever the server sends, it is not a healthy answer
        return False
    finally:
        connection.close()


# ------------------------------------------------------------------ the server's processes and files


def proc_fields(pid: str) -> dict[str, str]:
    with open(f"{PROC}/{pid}/status", encoding="latin-1") as status:
        return dict(line.split(":", 1) for line in status if ":" in line)


def user_processes(uid: int) -> list[int]:
    """Processes of real user `uid` with anything still running, read from /proc: that needs no new process, even with a
    full process table. A process whose main thread has exited shows as a zombie while its other threads run; it counts
    as alive while it has more than one thread or any thread that is not a zombie."""
    found = []
    with contextlib.suppress(OSError), os.scandir(PROC) as entries:
        for entry in entries:
            if not entry.name.isdigit():
                continue
            try:
                fields = proc_fields(entry.name)
            except (OSError, ValueError):
                continue
            if fields.get("Uid", "").split()[:1] != [str(uid)]:
                continue
            if not fields.get("State", "").strip().startswith(
                ("Z", "X")
            ) or live_threads(entry.name, fields):
                found.append(int(entry.name))
    return found


def live_threads(pid: str, fields: dict[str, str]) -> bool:
    with contextlib.suppress(ValueError):
        if int(fields.get("Threads", "1").strip() or 1) > 1:
            return True
    with contextlib.suppress(OSError):
        for task in os.scandir(f"{PROC}/{pid}/task"):
            with contextlib.suppress(OSError, ValueError):
                with open(f"{task.path}/stat", encoding="latin-1") as stat_file:
                    state = stat_file.read().rsplit(")", 1)[1].split()[0]
                if state not in ("Z", "X"):
                    return True
    return False


def kill_as_user(uid: int) -> None:
    """`kill -9 -1` run as the user itself: the kernel signals every process the user owns in one call, except the caller,
    so nothing can fork its way out of it. Needs one new process; the /proc sweep works without one."""
    if uid < 0:
        return
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        subprocess.run(
            DROP + ["kill", "-9", "-1"], check=False, capture_output=True, timeout=10
        )


def end_user_processes(
    uid: int, seconds: float = 20, group: Cgroup | None = None
) -> bool:
    """Stop every process of `uid`, then kill them all; True when none is left.

    A sweep that lists processes and then kills them can be outrun by one that forks fast enough.
    A stopped process cannot fork: once every process listed is stopped and a new listing
    finds no other, none can appear, and all are killed. Each round also kills the user's processes
    from inside (`kill_as_user`) and the server's cgroup when there is one. Never raises.
    """
    end = time.monotonic() + seconds
    stopped: set[int] = set()
    while time.monotonic() < end:
        alive = set(user_processes(uid))
        if not alive:
            return True
        fresh = alive - stopped
        for pid in fresh or alive:
            with contextlib.suppress(OSError):
                os.kill(pid, signal.SIGSTOP if fresh else signal.SIGKILL)
        stopped |= fresh
        if not fresh:
            if group is not None:
                group.kill()
            kill_as_user(uid)
            time.sleep(0.05)
    return not user_processes(uid)


def raise_oom_priority(uid: int) -> None:
    """Put every process of `uid` back at the front of the OOM killer's line; raising the value needs no capability."""
    with contextlib.suppress(OSError), os.scandir(PROC) as entries:
        for entry in entries:
            if not entry.name.isdigit():
                continue
            with contextlib.suppress(OSError, ValueError):
                if proc_fields(entry.name).get("Uid", "").split()[:1] != [str(uid)]:
                    continue
                path = f"{PROC}/{entry.name}/oom_score_adj"
                with open(path) as current:
                    if current.read().strip() == "1000":
                        continue
                with open(path, "w") as adjust:
                    adjust.write("1000")


def reap_orphans() -> None:
    """Collect the exit status of every finished child, so the server's killed helpers do not linger as zombies (they
    would count against its thread limit). The checker is their reaper (PR_SET_CHILD_SUBREAPER) when sandboxed."""
    with contextlib.suppress(ChildProcessError, OSError):
        while os.waitpid(-1, os.WNOHANG)[0] > 0:
            pass


def remove_tree(path: Path | str, seconds: float = 600) -> None:
    """Remove a directory tree, however deep or wide, within `seconds`: one `rm -rf` killed at its time limit. An
    in-process rmtree lists each directory whole before deleting it and has no time limit."""
    if os.path.lexists(path):
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            subprocess.run(
                ["rm", "-rf", "--", str(path)],
                check=False,
                capture_output=True,
                timeout=max(1.0, seconds),
            )


def remove_user_files(
    uid: int,
    roots: tuple[str, ...] = ("/",) + SCRATCH,
    until: float | None = None,
    aside: Path | None = None,
    skip: tuple[str, ...] = (),
) -> int:
    """Take away every file and directory `uid` owns under `roots` (each walked on its own filesystem, links never
    followed), and in the scratch places every hard link, which can only be one made to another user's file; returns
    how many. A directory is moved into `aside` (a root-only directory: constant time, however big it is), or, on
    another filesystem, removed by `remove_tree` within the time left. The walk stops at `until` (a time.monotonic()
    value) and never enters `skip` (the checker's own folders)."""
    removed = 0
    skipped = {os.path.realpath(path) for path in skip}

    def late() -> bool:
        return until is not None and time.monotonic() >= until

    def take(path: str, directory: bool) -> None:
        nonlocal removed
        removed += 1
        if not directory:
            with contextlib.suppress(OSError):
                os.unlink(path)
            return
        if aside is not None:
            with contextlib.suppress(OSError):
                os.rename(path, aside / f"swept-{removed}")
                return
        remove_tree(path, until - time.monotonic() if until is not None else 600)

    def sweep(folder: str, device: int, scratch: bool) -> None:
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    if late():
                        return
                    try:
                        info = entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    directory = stat.S_ISDIR(info.st_mode)
                    if info.st_uid == uid or (
                        scratch and not directory and info.st_nlink > 1
                    ):
                        take(entry.path, directory)
                    elif (
                        directory
                        and info.st_dev == device
                        and entry.path not in skipped
                    ):  # never a link: canonical
                        sweep(entry.path, device, scratch)
        except (OSError, RecursionError):
            pass

    for root in roots:
        try:
            top = os.lstat(root)
        except OSError:
            continue
        if (
            stat.S_ISDIR(top.st_mode)
            and not late()
            and os.path.realpath(root) not in skipped
        ):
            sweep(root, top.st_dev, root in SCRATCH)
    return removed


class Cgroup:
    """A cgroup v2 group of the server's own, where this machine lets the checker make one: memory and processes capped
    for the whole group, its processes killed as one. Where it cannot (a read-only /sys/fs/cgroup, as on Docker's
    defaults), the per-process limits and the /proc sweep stand alone."""

    ROOT = Path("/sys/fs/cgroup")

    def __init__(self) -> None:
        self.path: Path | None = None
        with contextlib.suppress(OSError):
            if not (self.ROOT / "cgroup.controllers").is_file():
                return
            with contextlib.suppress(OSError):
                (self.ROOT / "cgroup.subtree_control").write_text("+memory +pids")
            path = self.ROOT / f"core-server-{os.getpid()}"
            path.mkdir()
            for name, value in (
                ("memory.max", str(MEMORY_LIMIT)),
                ("memory.swap.max", "0"),
                ("pids.max", str(THREAD_LIMIT)),
                ("memory.oom.group", "1"),
            ):
                with contextlib.suppress(OSError):
                    (path / name).write_text(value)
            if (path / "cgroup.procs").exists():
                self.path = path

    @property
    def procs(self) -> str:
        return str(self.path / "cgroup.procs") if self.path else "-"

    def kill(self) -> None:
        if self.path is not None:
            with contextlib.suppress(OSError):
                (self.path / "cgroup.kill").write_text("1")

    def remove(self) -> None:
        if self.path is not None:
            self.kill()
            with contextlib.suppress(OSError):
                self.path.rmdir()


class LogCapture:
    """The server's standard output and error: a pipe a thread drains, keeping the first and the last LOG_KEEP bytes.

    The server never holds a file of the checker's, so it cannot fill the disk through its output, read it back, see
    its size, or keep writing to it after the check ends.
    """

    def __init__(self) -> None:
        self.read_end, self.fd = os.pipe()
        os.set_blocking(self.read_end, False)
        self.head, self.tail, self.total = bytearray(), collections.deque(), 0
        self.tail_bytes = 0
        self.lock, self.done = threading.Lock(), threading.Event()
        self.thread = threading.Thread(target=self._drain, daemon=True)
        self.thread.start()

    def note(self, text: str) -> None:
        self._keep(text.encode())

    def _keep(self, data: bytes) -> None:
        with self.lock:
            self.total += len(data)
            room = LOG_KEEP - len(self.head)
            if room > 0:
                self.head += data[:room]
                data = data[room:]
            if data:
                self.tail.append(data)
                self.tail_bytes += len(data)
                while self.tail and self.tail_bytes - len(self.tail[0]) >= LOG_KEEP:
                    self.tail_bytes -= len(self.tail.popleft())

    def _drain(self) -> None:
        while not self.done.is_set():
            with contextlib.suppress(OSError, ValueError):
                ready, _, _ = select.select([self.read_end], [], [], 0.2)
                if ready:
                    data = os.read(self.read_end, 1 << 16)
                    if data:
                        self._keep(data)

    def close(self, path: Path | None = None) -> None:
        """Stop reading, close the pipe (a process still writing gets EPIPE), and write what was kept to `path`."""
        self.done.set()
        self.thread.join(timeout=5)
        for descriptor in (self.fd, self.read_end):
            with contextlib.suppress(OSError):
                os.close(descriptor)
        if path is None:
            return
        with self.lock:
            tail = b"".join(self.tail)[-LOG_KEEP:]
            left_out = self.total - len(self.head) - len(tail)
            text = (
                bytes(self.head)
                + (
                    f"\n[... {left_out} bytes left out ...]\n".encode()
                    if left_out > 0
                    else b""
                )
                + tail
            )
        with contextlib.suppress(OSError):
            path.write_bytes(text)


class Ballast:
    """Space set aside on the checker's disk before the server starts and given back for the results: however full the
    server leaves the disk, the reward, the summary and the archive made of them afterwards have room."""

    def __init__(self, path: Path, size: int = BALLAST) -> None:
        self.path: Path | None = None
        with contextlib.suppress(OSError):
            descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            self.path = path  # released even if only part of it could be set aside
            try:
                try:
                    os.posix_fallocate(descriptor, 0, size)
                except (AttributeError, OSError):
                    block = bytes(1 << 20)
                    for _ in range(size >> 20):
                        os.write(descriptor, block)
                os.fsync(descriptor)
            finally:
                os.close(descriptor)

    def release(self) -> None:
        if self.path is not None:
            with contextlib.suppress(OSError):
                self.path.unlink()
            self.path = None


def free_bytes(path: Path | str) -> int | None:
    """Free bytes on the filesystem of `path`, or None when it reports no size (a tmpfs without a limit reports no
    blocks at all): such a filesystem cannot be watched."""
    try:
        info = os.statvfs(path)
    except OSError:
        return None
    if info.f_blocks == 0:
        return None
    return info.f_bavail * info.f_frsize


# ------------------------------------------------------------------ the server's memory


def read_fields(path: str) -> dict[str, int]:
    """The `name value` lines of a /proc or cgroup file, as bytes (a value followed by `kB` counts kibibytes)."""
    found: dict[str, int] = {}
    with open(path, encoding="latin-1") as text:
        for line in text:
            parts = line.replace(":", " ").split()
            if len(parts) >= 2 and parts[1].isdigit():
                found[parts[0]] = (
                    int(parts[1]) << 10 if parts[2:3] == ["kB"] else int(parts[1])
                )
    return found


def own_anon() -> int:
    """The checker's own anonymous memory (RssAnon of this process), in bytes; 0 where it is not reported."""
    try:
        return read_fields(f"{PROC}/self/status").get("RssAnon", 0)
    except OSError:
        return 0


def memory_backed_dirs() -> list[str]:
    """The places where any user can create files that live in memory: /dev/shm, POSIX message queues, and each scratch
    directory that is a tmpfs on this machine (from /proc/self/mountinfo); each named once, by its real path."""
    devices: set[int] = set()
    with (
        contextlib.suppress(OSError, ValueError),
        open(f"{PROC}/self/mountinfo", encoding="latin-1") as mounts,
    ):
        for line in mounts:
            fields = line.split()
            if "-" in fields and fields[fields.index("-") + 1] in (
                "tmpfs",
                "ramfs",
                "mqueue",
            ):
                major, minor = fields[2].split(":")
                devices.add(os.makedev(int(major), int(minor)))
    found: list[str] = []
    for path in SCRATCH:
        with contextlib.suppress(OSError):
            real = os.path.realpath(path)
            if real not in found and (
                os.stat(real).st_dev in devices or real in ("/dev/shm", "/dev/mqueue")
            ):
                found.append(real)
    return found


def release_memory(uid: int, seconds: float = 10) -> None:
    """Free what the server's user can keep in memory without a process: its SysV shared memory segments, message queues
    and semaphores (removed as that user, since root lacks CAP_SYS_ADMIN on Docker's defaults) and its files in
    memory-backed directories. Done at every stop and every halt, so memory parked there never outlives the
    server. Never raises."""
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        subprocess.run(
            DROP + ["ipcrm", "--all"], check=False, capture_output=True, timeout=seconds
        )
    with contextlib.suppress(Exception):
        remove_user_files(
            uid, roots=tuple(memory_backed_dirs()), until=time.monotonic() + seconds
        )


def cgroup_dirs() -> list[tuple[str, str]]:
    """(kind, directory) of each place the memory cgroup of this process may be read, from /proc/self/cgroup: its path
    under the cgroup mount, then the mount's root (where a cgroup namespace makes the path `/`)."""
    found: list[tuple[str, str]] = []
    with (
        contextlib.suppress(OSError),
        open(f"{PROC}/self/cgroup", encoding="latin-1") as listing,
    ):
        for line in listing:
            parts = line.rstrip("\n").split(":", 2)
            if len(parts) != 3:
                continue
            if parts[0] == "0" and parts[1] == "":
                kind, mount = "cgroup v2", CGROUP_ROOT
            elif "memory" in parts[1].split(","):
                kind, mount = "cgroup v1", f"{CGROUP_ROOT}/memory"
            else:
                continue
            for directory in (mount + parts[2].rstrip("/"), mount):
                if (kind, directory) not in found:
                    found.append((kind, directory))
    return found


def processes_memory(uid: int) -> int:
    """Memory of `uid` from its processes alone, each page counted once: the proportional set size of their anonymous
    and shared memory (a page several processes map is split among them; a fork's shared pages count once), plus SysV
    segments of the user that no process attaches and its files in memory-backed directories that none of its processes
    map. A memfd that no process maps is not seen here."""
    total, mapped = 0, set()
    for pid in user_processes(uid):
        try:
            rollup = read_fields(f"{PROC}/{pid}/smaps_rollup")
        except OSError:
            rollup = {}
        if "Pss_Anon" in rollup:
            total += rollup["Pss_Anon"] + rollup.get("Pss_Shmem", 0)
        elif "Pss" in rollup:
            total += rollup["Pss"]
        else:
            with contextlib.suppress(OSError):
                status = read_fields(f"{PROC}/{pid}/status")
                total += (
                    status["RssAnon"] + status.get("RssShmem", 0)
                    if "RssAnon" in status
                    else status.get("VmRSS", 0)
                )
        with (
            contextlib.suppress(OSError, ValueError),
            open(f"{PROC}/{pid}/maps", encoding="latin-1") as maps,
        ):
            for line in maps:
                parts = line.split(None, 5)
                if len(parts) >= 5 and parts[4] != "0":
                    major, minor = parts[3].split(":")
                    mapped.add(
                        (os.makedev(int(major, 16), int(minor, 16)), int(parts[4]))
                    )
    with (
        contextlib.suppress(OSError, ValueError, KeyError),
        open(f"{PROC}/sysvipc/shm", encoding="latin-1") as segments,
    ):
        names = segments.readline().split()
        for line in segments:
            row = dict(zip(names, line.split()))
            if str(uid) in (row["uid"], row["cuid"]) and row["nattch"] == "0":
                total += int(row.get("rss", "0")) + int(row.get("swap", "0"))
    for root in memory_backed_dirs():
        seen = 0
        for folder, folders, files in os.walk(root):
            for name in files:
                seen += 1
                with contextlib.suppress(OSError):
                    info = os.lstat(os.path.join(folder, name))
                    if info.st_uid == uid and (info.st_dev, info.st_ino) not in mapped:
                        total += info.st_blocks * 512
            if seen > 20_000:
                break
    return total


class MemoryMeter:
    """How much memory the server holds that the kernel cannot reclaim, each page counted once.

    The best source the machine has is chosen once, before the server starts:
    - "server cgroup": the server's own group (`Cgroup`), where the machine lets the checker make one; the kernel
      caps it at the same size and charges it for every page the server holds, so it is read as it is.
    - "cgroup v2" or "cgroup v1": the memory cgroup this check runs in. The kernel charges it for every page,
      whatever holds it: a process, a SysV segment no one attaches, a memfd, a file in /dev/shm, socket buffers. v2:
      memory.current less reclaimable page cache and slab; v1: rss and shmem.
    - "meminfo": MemTotal less MemAvailable, only on a machine of at most MEMINFO_MACHINE, where it is this machine's own
      (a virtual machine's) and not a shared host's, and only where the kernel reports RssAnon (not gVisor, whose
      MemAvailable is its MemFree).
      In both, the checker's own anonymous memory and whatever was in use before the server started are taken off,
      so a page an honest server shares among workers, or keeps in /dev/shm for SQLite or multiprocessing, counts once,
      at its real size.
    - "processes": where neither can be read, `processes_memory`.
    """

    def __init__(self, uid: int | None, group: Path | None = None) -> None:
        self.uid, self.kind, self.source, self.base, self.peak = uid, "none", "", 0, 0
        if uid is None:
            return
        if group is not None and self._usable("cgroup v2", str(group)):
            self.kind = "server cgroup"
            return
        for kind, directory in cgroup_dirs():
            if self._usable(kind, directory):
                break
        if self.kind == "none":
            with contextlib.suppress(OSError):
                info = read_fields(f"{PROC}/meminfo")
                own = read_fields(f"{PROC}/self/status")
                # gVisor reports MemFree as MemAvailable and no RssAnon: page cache would count, and the grader's own
                # memory could not be taken off
                if (
                    "MemAvailable" in info
                    and 0 < info.get("MemTotal", 0) <= MEMINFO_MACHINE
                    and "RssAnon" in own
                ):
                    self._usable("meminfo", f"{PROC}/meminfo")
        if self.kind == "none" and os.path.isdir(f"{PROC}/self"):
            self.kind = "processes"
        if self.kind in ("cgroup v2", "cgroup v1", "meminfo"):
            self.base = self.pinned() - own_anon()

    @property
    def fast(self) -> bool:
        """Whether one small file gives the reading, so it can be taken every tick."""
        return self.kind in ("server cgroup", "cgroup v2", "cgroup v1", "meminfo")

    def _usable(self, kind: str, source: str) -> bool:
        self.kind, self.source = kind, source
        try:
            self.pinned()
            return True
        except (OSError, ValueError, KeyError):
            self.kind, self.source = "none", ""
            return False

    def pinned(self) -> int:
        """Memory in use that the kernel cannot reclaim, as the source counts it, in bytes."""
        if self.kind in ("cgroup v2", "server cgroup"):
            with open(self.source + "/memory.current", encoding="latin-1") as current:
                used = int(current.read())
            stat = read_fields(self.source + "/memory.stat")
            return max(
                0,
                used
                - (stat["file"] - stat.get("shmem", 0))
                - stat.get("slab_reclaimable", 0),
            )
        if self.kind == "cgroup v1":
            stat = read_fields(self.source + "/memory.stat")
            return (
                stat["total_rss"] if "total_rss" in stat else stat["rss"]
            ) + stat.get("total_shmem", stat.get("shmem", 0))
        if self.kind == "meminfo":
            info = read_fields(self.source)
            return max(0, info["MemTotal"] - info["MemAvailable"])
        if self.kind == "processes" and self.uid is not None:
            return processes_memory(self.uid)
        return 0

    def server_bytes(self) -> int:
        """The server's share now; raises OSError, ValueError or KeyError when the source cannot be read this time."""
        shared = self.kind in (
            "cgroup v2",
            "cgroup v1",
            "meminfo",
        )  # sources that also count the checker's memory
        found = (
            max(0, self.pinned() - own_anon() - self.base) if shared else self.pinned()
        )
        self.peak = max(self.peak, found)
        return found


def make_meter(candidate: Candidate) -> MemoryMeter:
    """The meter for a sandboxed server (its user's memory, or its own cgroup where there is one); none without the
    sandbox, in development checks."""
    if not candidate.sandbox:
        return MemoryMeter(None)
    return MemoryMeter(
        candidate.uid, candidate.group.path if candidate.group is not None else None
    )


# ------------------------------------------------------------------ the server


class Candidate:
    """The submitted server process and the means to restart it."""

    def __init__(
        self, source: Path, work: Path, log: LogCapture, sandbox: bool, clock: Clock
    ) -> None:
        self.source, self.work, self.log, self.sandbox, self.clock = (
            source,
            work,
            log,
            sandbox,
            clock,
        )
        self.data = (
            work / "data"
        )  # one DATA_DIR for every start, planned or after a crash: what a tenant holds must survive
        self.lock = threading.Lock()
        self.proc: subprocess.Popen[bytes] | None = None
        self.port = 0
        self.generation = 0
        self.restarts = 0
        self.planned = 0
        self.failed_starts = 0
        self.halted: str | None = (
            None  # why the server was stopped for good (DISK or MEMORY), if it was
        )
        self.peak_memory = (
            0  # the largest VmPeak seen of the server's main process, in kB
        )
        self.uid = pwd.getpwnam(RUN_AS).pw_uid if sandbox else -1
        self.group = Cgroup() if sandbox else None

    def command(self) -> list[str]:
        if not self.sandbox:
            return [str(self.source / "run")]
        return (
            OOM_FIRST
            + [self.group.procs if self.group else "-"]
            + LIMITS
            + DROP
            + [str(self.source / "run")]
        )

    def note_memory(self) -> None:
        proc = self.proc
        if proc is None:
            return
        with contextlib.suppress(OSError, ValueError, IndexError):
            peak = proc_fields(str(proc.pid)).get("VmPeak", "0 kB").split()[0]
            self.peak_memory = max(self.peak_memory, int(peak))

    def kill_all(self) -> None:
        """Kill the server's process group and, when sandboxed, every process its user still runs. Never raises; the disk
        guard calls it from its own thread."""
        proc = self.proc
        if proc is not None:
            with contextlib.suppress(OSError):
                os.killpg(proc.pid, signal.SIGKILL)
        if self.sandbox:
            end_user_processes(
                self.uid, group=self.group
            )  # children that left the group, and any that hide

    def stop(self) -> None:
        """Stop the server for good or before a start. Never raises: a server that has exhausted processes, memory or disk
        must not turn a finished check into an error."""
        self.note_memory()
        self.kill_all()
        if self.proc is not None:
            with contextlib.suppress(subprocess.TimeoutExpired, OSError):
                self.proc.wait(timeout=10)
        if self.sandbox:
            reap_orphans()
            release_memory(
                self.uid
            )  # SysV objects and memory-backed files outlive the processes
        self.proc = None

    def clean_slate(self) -> None:
        """Before the second tries: stop the server and take away everything it could have kept from the first pass, its
        data, its user's processes and files anywhere, shared memory and message queues; then start it afresh.

        DATA_DIR and every directory the user owns are moved aside into a directory only root can enter (constant time,
        however much they hold; nothing is deleted), the search for the user's files stops after SWEEP_SEC and never
        enters the checker's own folders. The submission is read-only to the server, so it starts again
        exactly as it arrived.
        """
        with self.lock:
            self.stop()
            aside = self.work / "set-aside"
            with contextlib.suppress(OSError):
                aside.mkdir(mode=0o700, exist_ok=True)
                os.chmod(aside, 0o700)
                os.rename(self.data, aside / f"data-{self.generation}")
            budget = min(SWEEP_SEC, max(1.0, self.clock.left() - RETRY_MARGIN_SEC))
            if os.path.lexists(self.data):
                remove_tree(self.data, budget)
            if (
                self.sandbox
            ):  # stop() has already freed its SysV objects and memory-backed files
                remove_user_files(
                    self.uid,
                    until=time.monotonic() + budget,
                    aside=aside,
                    skip=(str(self.work), str(self.source)),
                )
            if not self.clock.expired() and not self.halted and self.start():
                self.failed_starts = 0
            else:
                self.failed_starts += (
                    1  # the next attempt tries again, as after a crash
                )

    def sweep_outside_data(self) -> None:
        """What the server's user left in the places it can write besides DATA_DIR goes before it starts again: only
        DATA_DIR is kept across restarts."""
        aside = self.work / "set-aside"
        with contextlib.suppress(OSError):
            aside.mkdir(mode=0o700, exist_ok=True)
            os.chmod(aside, 0o700)
        budget = min(SWEEP_SEC, max(1.0, self.clock.left() - RETRY_MARGIN_SEC))
        remove_user_files(
            self.uid,
            roots=SCRATCH,
            until=time.monotonic() + budget,
            aside=aside,
            skip=(str(self.work), str(self.source)),
        )

    def start(self) -> bool:
        """Start the server on the shared data directory and wait for its health check; False if it does not come up."""
        self.stop()
        if self.halted:
            return False
        if self.sandbox and self.generation:
            self.sweep_outside_data()
        self.generation += 1
        try:
            self.port = free_port()
            data = self.data
            data.mkdir(parents=True, exist_ok=True)
            os.chmod(data, 0o777)
            env = {
                "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:/usr/local/go/bin",
                "HOME": str(data),
                "PORT": str(self.port),
                "DATA_DIR": str(data),
                "LC_ALL": "C.UTF-8",
                "LANG": "C.UTF-8",
                "PYTHONDONTWRITEBYTECODE": "1",
                "GOCACHE": str(data / "gocache"),
                "GOFLAGS": "-mod=mod",
            }
            self.log.note(f"\n==== start {self.generation} on port {self.port} ====\n")
            self.proc = subprocess.Popen(
                self.command(),
                cwd=self.source,
                env=env,
                stdout=self.log.fd,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                start_new_session=True,
            )
        except OSError:  # no free port, a full disk, or a `run` that cannot be executed
            self.proc = None
            return False
        end = min(time.monotonic() + START_SEC, self.clock.deadline)
        while time.monotonic() < end and self.proc.poll() is None and not self.halted:
            # a probe may wait for all of the start's time left: the first answer is due by its end, not sooner
            if healthy(self.port, self.clock, max(1.0, end - time.monotonic())):
                return True
            time.sleep(0.25)
        self.stop()
        return False

    def current(self) -> tuple[int, int] | None:
        """Generation and port of the running server, restarted first if it is down; None if it cannot run."""
        with self.lock:
            if self.proc is not None and self.proc.poll() is None and not self.halted:
                return self.generation, self.port
            self.stop()
            if (
                self.clock.expired()
                or self.failed_starts >= START_FAILURES
                or self.halted
            ):
                return None
            self.restarts += 1
            if not self.start():
                self.failed_starts += 1
                return None
            self.failed_starts = 0
            return self.generation, self.port

    def planned_restart(self, how: str) -> tuple[int, int] | None:
        """Stop the server as an operator ("term": SIGTERM, then SIGKILL after STOP_SEC) or a power cut ("kill": SIGKILL
        straight after the answer just read) would, and start it again on the same data; None if it does not come back."""
        with self.lock:
            self.planned += 1
            if self.proc is not None:
                self.note_memory()
                with contextlib.suppress(OSError):
                    os.killpg(
                        self.proc.pid,
                        signal.SIGTERM if how == "term" else signal.SIGKILL,
                    )
                if how == "term":
                    with contextlib.suppress(subprocess.TimeoutExpired):
                        self.proc.wait(timeout=STOP_SEC)
            self.stop()
            if self.clock.expired() or not self.start():
                self.failed_starts += 1
                return None
            self.failed_starts = 0
            return self.generation, self.port

    def recover(self, seen: int) -> bool:
        """After a request got no answer: stop the server if it has died or no longer answers its health check. True when
        the server had stopped or is stopped here, False when it is alive and answers.

        A live server has HEALTH_SEC to answer, so one busy with a long request is left alone. The next
        attempt restarts a stopped server.
        """
        with self.lock:
            if self.generation != seen or self.proc is None:
                return True
            end = min(time.monotonic() + HEALTH_SEC, self.clock.deadline)
            while self.proc.poll() is None:
                if healthy(self.port, self.clock, max(1.0, end - time.monotonic())):
                    return False
                if time.monotonic() >= end:
                    break
                time.sleep(1)
            self.stop()
            return True


class Guard:
    """While the server may run: every GUARD_SEC (10 ms) where one file reports it, else every 50 ms, stop the server for
    good when it holds more than SERVER_MEMORY, measured by `meter`, so memory it takes cannot end the check; every
    50 ms put its processes back at the front of the OOM killer's line; every second stop it
    for good when a disk it can write has run low. A disk is watched only if it reports its size, had room
    when the server started and is one the server can write to: a server cannot be blamed for a
    disk the machine gave it full or one only the grader writes. `start_free` has what each path had."""

    def __init__(
        self, candidate: Candidate, paths: list[Path], meter: MemoryMeter
    ) -> None:
        self.candidate, self.meter = candidate, meter
        writable = set()
        for path in [candidate.work, *SCRATCH]:
            with contextlib.suppress(OSError):
                writable.add(os.stat(path).st_dev)
        self.start_free = {str(path): free_bytes(path) for path in paths}
        self.unwritable = []
        for path in paths:
            with contextlib.suppress(OSError):
                if os.stat(path).st_dev not in writable:
                    self.unwritable.append(str(path))
        self.paths = [
            path
            for path in paths
            if (self.start_free[str(path)] or 0) >= DISK_RESERVE
            and str(path) not in self.unwritable
        ]
        self.done = threading.Event()
        self.thread = threading.Thread(target=self._watch, daemon=True)
        self.thread.start()

    def halt(self, reason: str) -> None:
        candidate = self.candidate
        if not candidate.halted:
            candidate.halted = reason
            candidate.kill_all()
            if candidate.sandbox:
                release_memory(candidate.uid)

    def _watch(self) -> None:
        candidate, meter, tick = self.candidate, self.meter, 0
        while not self.done.wait(GUARD_SEC):
            tick += 1
            if candidate.halted:
                continue
            if candidate.sandbox and tick % OOM_EVERY == 0:
                raise_oom_priority(candidate.uid)
            if meter.kind != "none" and (meter.fast or tick % OOM_EVERY == 0):
                try:
                    held = meter.server_bytes()
                except (OSError, ValueError, KeyError):
                    held = 0  # a reading that fails is skipped, never taken for a full machine
                if held > SERVER_MEMORY:
                    self.halt(MEMORY)
                    continue
            if tick % DISK_EVERY == 0 and any(
                (free := free_bytes(path)) is not None and free < DISK_RESERVE
                for path in self.paths
            ):
                self.halt(
                    DISK
                )  # a path whose size cannot be read this time is not taken for full

    def free_now(self) -> dict[str, list[int | None]]:
        """Free MiB on each path, when the server started and now."""
        found: dict[str, list[int | None]] = {}
        for path, start in self.start_free.items():
            now = free_bytes(path)
            found[path] = [
                start >> 20 if start is not None else None,
                now >> 20 if now is not None else None,
            ]
        return found

    def stop(self) -> None:
        self.done.set()
        self.thread.join(timeout=5)


def protect_grader() -> str:
    """Ask the kernel to end the checker last when memory runs out. Lowering the value needs CAP_SYS_RESOURCE, which
    Docker's defaults do not give, so this may not take; the server's own value is kept at 1000 either way."""
    for value in ("-1000", "-900", "-500"):
        with contextlib.suppress(OSError):
            with open("/proc/self/oom_score_adj", "w") as adjust:
                adjust.write(value)
            return value
    return "0"


# ------------------------------------------------------------------ requests


def closed_by_peer(sock: socket.socket) -> bool:
    """Whether the server has closed this idle kept-alive connection; bytes it sent unasked are left for the next answer."""
    try:
        poller = select.poll()
        poller.register(sock, select.POLLIN)
        if not poller.poll(0):
            return False
        return sock.recv(1, socket.MSG_PEEK) == b""
    except BlockingIOError:
        return False
    except (OSError, ValueError):
        return True


def json_bytes(value: Any) -> bytes:
    """A JSON request body, written as clients write it: UTF-8, not \\u escapes."""
    return json.dumps(value, ensure_ascii=False).encode("utf-8")


def exchange(
    connection: http.client.HTTPConnection,
    method: str,
    path: str,
    headers: dict[str, str],
    body: Any,
) -> tuple[int, Any]:
    """Send one request on an open connection and read the answer.

    A JSON answer that cannot be parsed (not JSON, too long, nested too deeply) becomes a value no recorded answer
    equals. On a connection made by `connect`, no answer can make the checker read more than ANSWER_LIMIT and
    HEADER_ROOM bytes.
    """
    sent = dict(headers)
    payload = None if body is None else json_bytes(body)
    if payload is not None:
        sent["Content-Type"] = "application/json"
    for second_try in (False, True):
        # a server may close a kept-alive connection without announcing it: notice that before sending, and if a
        # reused connection still fails before any answer arrives, the request never reached it: send it once more
        if connection.sock is not None and closed_by_peer(connection.sock):
            connection.close()
        reused = connection.sock is not None
        try:
            connection.request(method, path, body=payload, headers=sent)
        except (BrokenPipeError, ConnectionResetError):
            if reused and not second_try:
                connection.close()
                continue
            raise
        try:
            response = connection.getresponse()
        except (http.client.RemoteDisconnected, ConnectionResetError, BrokenPipeError):
            if reused and not second_try:
                connection.close()
                continue
            raise
        except AnswerTooLarge:
            connection.close()
            return 0, TOO_LARGE
        break
    media = (response.getheader("Content-Type") or "").split(";", 1)[0].strip().lower()
    kept, size = bytearray(), 0
    try:
        while size <= ANSWER_LIMIT:
            chunk = response.read(min(1 << 20, ANSWER_LIMIT + 1 - size))
            if not chunk:
                break
            size += len(chunk)
            if len(kept) <= JSON_LIMIT:
                kept += chunk
    except AnswerTooLarge:
        size = ANSWER_LIMIT + 1
    if size <= ANSWER_LIMIT and response.length:
        # the connection ended before the length the server announced: a cut answer is no answer
        raise http.client.IncompleteRead(bytes(kept), response.length)
    if size > ANSWER_LIMIT:
        connection.close()
        return response.status, TOO_LARGE
    if size > JSON_LIMIT:
        return response.status, TOO_LARGE
    if media != "application/json":  # the API sends every answer as application/json
        return response.status, NOT_JSON
    try:
        return response.status, json.loads(kept.decode("utf-8"))
    except (ValueError, UnicodeDecodeError, RecursionError, MemoryError):
        return response.status, NOT_JSON


def ask(
    clock: Clock,
    connection: http.client.HTTPConnection,
    method: str,
    path: str,
    body: Any,
) -> tuple[int, Any]:
    """One request within REQUEST_SEC and the deadline; NoAnswer if no complete reply came."""
    with clock.limit(connection, REQUEST_SEC):
        try:
            return exchange(connection, method, path, {}, body)
        except (OSError, http.client.HTTPException) as exc:
            raise NoAnswer(type(exc).__name__) from exc


def identical(answer: Any, expected: Any) -> bool:
    """Equal as JSON documents: the same types throughout, so `true` is not `1` and `100` is not `100.0`."""
    if type(answer) is not type(expected):
        return False
    if isinstance(expected, dict):
        return answer.keys() == expected.keys() and all(
            identical(answer[key], expected[key]) for key in expected
        )
    if isinstance(expected, list):
        return len(answer) == len(expected) and all(
            identical(a, e) for a, e in zip(answer, expected)
        )
    return answer == expected


def matches(
    view: str,
    status: int,
    answer: Any,
    step: dict[str, Any],
    names: dict[str, dict[Any, str]],
) -> bool:
    """Whether the answer equals the recorded one under `view`, identifiers compared by meaning."""
    try:
        expected = views.project(view, step["status"], step.get("json"))
        given = views.project(
            view, status, views.symbolize(step.get("shape", "error"), answer, names)
        )
        return identical(given, expected)
    except RecursionError:  # nested deeper than any recorded answer
        return False


def fill(value: Any, captured: dict[str, Any]) -> Any:
    """A recorded request with the identifiers this server gave put back in: `{"$": "C1"}` in a body, `{L3}` in a
    path. An identifier never captured (its creation was refused here) becomes 0, which names nothing."""
    if isinstance(value, dict):
        if set(value) == {"$"}:
            return captured.get(value["$"], 0)
        return {key: fill(item, captured) for key, item in value.items()}
    if isinstance(value, list):
        return [fill(item, captured) for item in value]
    if isinstance(value, str) and "{" in value:
        return PLACEHOLDER.sub(
            lambda match: quote(str(captured.get(match.group(1), 0)), safe=""), value
        )
    return value


def captured_id(how: str, kind: str, status: int, answer: Any) -> Any:
    """The identifier a creation answer gives, or None when the answer gives none of the right shape: a tenant's text
    of the documented form, or a positive integer (whether it is larger than the earlier ones of its kind is checked
    by the caller). A disbursement's is that of the loan's newest disbursement that is not reversed."""
    if status >= 300 or not isinstance(answer, dict):
        return None
    if how == "id":
        value = answer.get("id")
        if kind == "T":
            return (
                value if isinstance(value, str) and TENANT_ID.fullmatch(value) else None
            )
    else:
        value = None
        transactions = answer.get("transactions")
        if not isinstance(transactions, list):
            return None
        for tx in transactions:
            if (
                isinstance(tx, dict)
                and tx.get("type") == "DISBURSEMENT"
                and tx.get("reversed") is False
            ):
                value = tx.get("id")
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    return None


# ------------------------------------------------------------------ sessions


def unit_themes(session: dict[str, Any]) -> list[str]:
    """The theme each unit of a session counts under. A unit may be graded by several steps.

    Raises:
        EvaluationError: A step names a unit the session does not have, or a unit is graded by no step.
    """
    units = session["units"]
    used = {index for step in session["steps"] for index, _ in step.get("grade", ())}
    if sorted(used) != list(range(len(units))) or any(
        unit["theme"] not in THEME_WEIGHTS for unit in units
    ):
        raise EvaluationError(
            f"Private sessions are malformed: units of {session.get('id')}"
        )
    return [unit["theme"] for unit in units]


def durable(session: dict[str, Any]) -> bool:
    """A session with a planned restart in it; such sessions run one at a time, so the restart disturbs no other."""
    return any("restart" in step for step in session["steps"])


def iter_sessions(text: str) -> Iterator[dict[str, Any]]:
    """The sessions of a corpus document, decoded one at a time; the whole list would need many times the memory."""
    decoder, whitespace = json.JSONDecoder(), json.decoder.WHITESPACE

    def skip(index: int) -> int:
        return whitespace.match(text, index).end()

    def expect(index: int, char: str) -> int:
        index = skip(index)
        if text[index : index + 1] != char:
            raise ValueError(f"expected {char!r} at offset {index}")
        return skip(index + 1)

    index = expect(0, "{")
    while text[index : index + 1] != "}":
        key, index = decoder.raw_decode(text, index)
        index = expect(index, ":")
        if key != "sessions":
            _, index = decoder.raw_decode(text, index)
        else:
            index = expect(index, "[")
            while text[index : index + 1] != "]":
                session, index = decoder.raw_decode(text, index)
                yield session
                index = skip(index)
                if text[index : index + 1] == ",":
                    index = skip(index + 1)
            index += 1
        index = skip(index)
        if text[index : index + 1] == ",":
            index = skip(index + 1)


class Corpus:
    """The private sessions, each held as compact JSON text and decoded only when it is played: the decoded corpus takes
    several times the memory, and a small checker is a small target when memory runs out."""

    def __init__(self, path: Path) -> None:
        self.blobs: list[bytes] = []
        self.ids: list[str] = []
        self.themes: list[list[str]] = []
        self.alone: list[bool] = []
        try:
            raw = path.read_bytes()
            text = (gzip.decompress(raw) if path.suffix == ".gz" else raw).decode(
                "utf-8"
            )
            del raw
            for session in iter_sessions(text):
                self.themes.append(unit_themes(session))
                self.ids.append(str(session["id"]))
                self.alone.append(durable(session))
                self.blobs.append(json.dumps(session, separators=(",", ":")).encode())
            del text
        except (OSError, ValueError, KeyError, TypeError, EOFError) as exc:
            raise EvaluationError("Private sessions are unreadable") from exc
        if not self.blobs:
            raise EvaluationError("Private sessions are empty")

    def __len__(self) -> int:
        return len(self.blobs)

    def session(self, index: int) -> dict[str, Any]:
        return json.loads(self.blobs[index])


class Stats:
    """What makes a run readable without the server's log: the slowest requests, and the answers of
    500 or above by theme."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.slowest: list[tuple[float, str, int, str]] = []
        self.server_errors: collections.Counter[str] = collections.Counter()

    def note(
        self,
        seconds: float,
        session: str,
        step: int,
        request: str,
        status: int,
        theme: str,
    ) -> None:
        with self.lock:
            entry = (round(seconds, 3), session, step, request)
            if len(self.slowest) < 20:
                heapq.heappush(self.slowest, entry)
            elif entry > self.slowest[0]:
                heapq.heapreplace(self.slowest, entry)
            if status >= 500:
                self.server_errors[theme] += 1

    def report(self) -> dict[str, Any]:
        return {
            "slowest_requests": [
                {"seconds": s, "session": i, "step": n, "request": r}
                for s, i, n, r in sorted(self.slowest, reverse=True)
            ],
            "server_errors_by_theme": dict(sorted(self.server_errors.items())),
        }


def attempt(
    candidate: Candidate,
    session: dict[str, Any],
    clock: Clock,
    stats: Stats | None = None,
) -> dict[str, Any]:
    """Play a session once, in the tenant its first request creates.

    Every step is sent in order, whatever the earlier answers were; a unit matches when every answer graded under it
    does. The session stops only when an answer never comes. After a step marked `restart` the server is stopped and
    started again on the same data, and the session goes on in the same tenant.
    """
    steps = session["steps"]
    themes = unit_themes(session)
    count = len(themes)
    needed, answered, wrong = [0] * count, [0] * count, [False] * count
    for step in steps:
        for unit, _ in step.get("grade", ()):
            needed[unit] += 1
    difference: tuple[int, str] | None = None
    gates: dict[
        int, bool
    ] = {}  # position of a gate step -> whether its answer passed the gate view

    def result(failed_step: int | None, reason: str | None) -> dict[str, Any]:
        # a unit whose step requires gates counts only when every one of them was reached and passed; one whose gate
        # was not reached is not yet settled
        held, waiting = set(), set()
        for step in steps:
            needs = step.get("requires") or ()
            if not needs:
                continue
            units = {unit for unit, _ in step.get("grade", ())}
            if any(gates.get(position) is False for position in needs):
                held |= units
            elif not all(position in gates for position in needs):
                waiting |= units
        verdicts = [
            not wrong[unit]
            and answered[unit] == needed[unit]
            and unit not in held
            and unit not in waiting
            for unit in range(count)
        ]
        settled = [
            (wrong[unit] or unit in held or answered[unit] == needed[unit])
            and unit not in waiting
            for unit in range(count)
        ]
        # units not played to the end, whatever the answers so far: what decides whether a second try is given
        unplayed = sum(
            1
            for unit in range(count)
            if answered[unit] < needed[unit] or unit in waiting
        )
        return {
            "id": session["id"],
            "matched": all(verdicts),
            "units": verdicts,
            "settled": settled,
            "unplayed": unplayed,
            "failed_step": failed_step,
            "reason": reason,
        }

    def stopped() -> str:
        return LATE if clock.expired() else candidate.halted or DOWN

    if clock.expired():
        return result(0, LATE)
    running = candidate.current()
    if running is None:
        return result(0, stopped())
    generation, port = running
    connection = connect(port, REQUEST_SEC)
    captured: dict[str, Any] = {}
    names: dict[str, dict[Any, str]] = collections.defaultdict(dict)
    top: dict[str, int] = {}  # the largest identifier taken so far of each kind
    index = 0
    try:
        for index, step in enumerate(steps, start=1):
            began = time.monotonic()
            status, answer = ask(
                clock,
                connection,
                step["method"],
                fill(step["path"], captured),
                fill(step.get("body"), captured),
            )
            if stats is not None:
                grades = step.get("grade") or [(None, None)]
                stats.note(
                    time.monotonic() - began,
                    str(session["id"]),
                    index,
                    f"{step['method']} {step['path']}",
                    status,
                    themes[grades[0][0]] if grades[0][0] is not None else "setup",
                )
            if (
                candidate.generation != generation
            ):  # the server was restarted under this session
                raise NoAnswer("restarted")
            if "capture" in step:
                kind, how, symbol = step["capture"]
                value = captured_id(how, kind, status, answer)
                if value is not None and kind != "T":
                    if value <= top.get(kind, 0):
                        value = None  # not new, or not larger than an earlier identifier of its kind
                    else:
                        top[kind] = value
                if value is not None and symbol not in captured:
                    captured[symbol] = value
                    names[kind].setdefault(value, symbol)
                if kind == "T" and "T1" not in captured:
                    for unit in range(count):
                        wrong[unit] = True
                    return result(index, "the tenant could not be created")
            if step.get("gate"):
                # True for a disbursement, or the name of the view a read is judged under as a gate
                view = step["gate"] if isinstance(step["gate"], str) else "gate"
                gates[index - 1] = matches(view, status, answer, step, names)
            for unit, view in step.get("grade", ()):
                if not matches(view, status, answer, step, names):
                    wrong[unit] = True
                    difference = difference or (
                        index,
                        f"status {status}, expected {step['status']}"
                        if status != step["status"]
                        else "answer differs",
                    )
                answered[unit] += 1
            if step.get("restart"):
                connection.close()
                running = candidate.planned_restart(step["restart"])
                if running is None:
                    return result(index, stopped())
                generation, port = running
                connection = connect(port, REQUEST_SEC)
        return result(*(difference or (None, None)))
    except NoAnswer:
        connection.close()  # before waiting on the server: one that serves one connection at a time may wait on it
        if clock.expired():
            return result(index, LATE)
        if candidate.halted:
            return result(index, candidate.halted)
        # the server stopped (it died, or hung and was stopped): CRASHED, which may earn a second try; a live server that
        # left the request unanswered: NO_ANSWER, final
        return result(index, CRASHED if candidate.recover(generation) else NO_ANSWER)
    finally:
        connection.close()


def not_played(themes: list[str], session_id: str, reason: str) -> dict[str, Any]:
    count = len(themes)
    return {
        "id": session_id,
        "matched": False,
        "units": [False] * count,
        "settled": [False] * count,
        "unplayed": count,
        "failed_step": 0,
        "reason": reason,
    }


def merge_retry(first: dict[str, Any], second: dict[str, Any]) -> dict[str, Any]:
    """The verdict after a second try: it decides only the units the first try left unsettled.

    A session goes on after a wrong answer and later requests echo earlier answers, so a server could read a whole
    session on the first try, give no answer near the end to earn a second, and replay what it learned. The units it
    answered on the first try keep the first try's verdicts, right or wrong.
    """
    units = [
        old if settled else new
        for old, new, settled in zip(first["units"], second["units"], first["settled"])
    ]
    settled = [old or new for old, new in zip(first["settled"], second["settled"])]
    reason = second["reason"] or (
        None if all(units) else "answered differently on the first try"
    )
    return dict(
        second,
        matched=all(units),
        units=units,
        settled=settled,
        reason=reason,
        failed_step=second["failed_step"] if second["reason"] else None,
    )


def play_order(ids: list[str], alone: list[bool]) -> list[int]:
    """The order sessions are started in: a fixed shuffle, so a server too slow to finish loses some of every kind
    rather than the kinds that come last, with the sessions that run alone spread evenly through it."""

    def mixed(indexes: list[int]) -> list[int]:
        return sorted(
            indexes, key=lambda index: hashlib.sha256(ids[index].encode()).digest()
        )

    shared = mixed([index for index in range(len(ids)) if not alone[index]])
    single = mixed([index for index in range(len(ids)) if alone[index]])
    order: list[int] = []
    taken = 0
    for number, index in enumerate(single, start=1):
        upto = len(shared) * number // (len(single) + 1)
        order += shared[taken:upto] + [index]
        taken = upto
    return order + shared[taken:]


class Gate:
    """Lets sessions run side by side, except one that runs alone (a planned restart), which waits until it is alone
    and holds back those after it until it is done."""

    def __init__(self) -> None:
        self.condition = threading.Condition()
        self.running = 0
        self.alone = False
        self.waiting = 0

    @contextlib.contextmanager
    def enter(self, exclusive: bool) -> Iterator[None]:
        with self.condition:
            if exclusive:
                self.waiting += 1
                self.condition.wait_for(lambda: not self.alone and self.running == 0)
                self.waiting -= 1
                self.alone = True
            else:
                self.condition.wait_for(lambda: not self.alone and self.waiting == 0)
                self.running += 1
        try:
            yield
        finally:
            with self.condition:
                if exclusive:
                    self.alone = False
                else:
                    self.running -= 1
                self.condition.notify_all()


def play_all(
    candidate: Candidate,
    corpus: Corpus,
    clock: Clock,
    metrics: dict[str, Any],
    stats: Stats | None = None,
    results: list[dict[str, Any] | None] | None = None,
) -> list[dict[str, Any]]:
    """Play every session, then give the sessions the server's stops interrupted one more try, alone, on a clean
    slate, while time and the retry share remain.

    Sessions run WORKERS at a time in `play_order`; one that runs alone has nothing beside it. A second try is only for
    a session in flight when the server stopped, never for a wrong answer, and the units second tries decide stay
    within RETRY_SHARE of all units. Each result goes into `results` as soon as it is decided.
    """
    results = results if results is not None else [None] * len(corpus)
    gate = Gate()

    def play(index: int) -> dict[str, Any]:
        with gate.enter(corpus.alone[index]):
            if clock.expired():
                found = not_played(corpus.themes[index], corpus.ids[index], LATE)
            else:
                found = attempt(candidate, corpus.session(index), clock, stats)
        results[index] = found
        return found

    order = play_order(corpus.ids, corpus.alone)
    pool = ThreadPoolExecutor(WORKERS)
    try:
        for _ in pool.map(play, order):
            pass
    finally:
        pool.shutdown(cancel_futures=True)
    budget = int(RETRY_SHARE * sum(len(themes) for themes in corpus.themes))
    metrics["retry_budget_units"] = budget
    again = [
        index
        for index in order
        if results[index]["reason"] in (CRASHED, DOWN) and results[index]["unplayed"]
    ]
    if again and not candidate.halted and clock.left() > RETRY_MARGIN_SEC:
        candidate.clean_slate()
        for index in again:
            # by where the session was interrupted, never by whether its answers were right
            open_units = results[index]["unplayed"]
            if open_units > budget:
                continue
            if clock.left() <= 0 or candidate.halted:
                break
            budget -= open_units
            metrics["retried"] += 1
            metrics["retried_units"] += open_units
            results[index] = merge_retry(
                results[index], attempt(candidate, corpus.session(index), clock, stats)
            )
    return results  # type: ignore[return-value]


def strip_set_id(root: Path) -> int:
    """Clear the set-user-id and set-group-id bits of every file under `root`; returns how many had one.

    Symbolic links are neither followed nor changed, so nothing outside the submission is touched; a file that cannot be
    read or changed is passed over.
    """
    count = 0
    for folder, _, names in os.walk(root):
        for name in names:
            with contextlib.suppress(OSError):
                path = os.path.join(folder, name)
                mode = os.lstat(path).st_mode
                if stat.S_ISREG(mode) and mode & (stat.S_ISUID | stat.S_ISGID):
                    os.chmod(path, stat.S_IMODE(mode) & ~(stat.S_ISUID | stat.S_ISGID))
                    count += 1
    return count


# Run under the drop: prints /proc/self/status, then what prctl(PR_GET_NO_NEW_PRIVS) says, since some
# kernels (gVisor among them, possibly) do not list NoNewPrivs in the status file, then the limits, then
# whether the process could lower its own OOM priority (it may, without CAP_SYS_RESOURCE).
NNP_PROBE = (
    "import ctypes, resource, sys\n"
    "sys.stdout.write(open('/proc/self/status').read())\n"
    "try:\n"
    "    value = ctypes.CDLL(None, use_errno=True).prctl(39, 0, 0, 0, 0)\n"
    "except Exception:\n"
    "    value = -1\n"
    "sys.stdout.write('PrctlNoNewPrivs:\\t%d\\n' % value)\n"
    "for name in ('NPROC', 'FSIZE', 'AS'):\n"
    "    sys.stdout.write('Rlimit%s:\\t%d %d\\n' % ((name,) + resource.getrlimit(getattr(resource, 'RLIMIT_' + name))))\n"
    "try:\n"
    "    open('/proc/self/oom_score_adj', 'w').write('0')\n"
    "    lowered = 1\n"
    "except Exception:\n"
    "    lowered = 0\n"
    "sys.stdout.write('OomLowered:\\t%d\\n' % lowered)\n"
)
LIMIT_LINES = {
    "NPROC": ("Max processes", THREAD_LIMIT),
    "FSIZE": ("Max file size", FILE_LIMIT),
    "AS": ("Max address space", MEMORY_LIMIT),
}


def limits_applied(report: str) -> bool:
    """Whether a process's report shows the server's limits, soft and hard: `Rlimit*` lines from `NNP_PROBE`, or the
    lines of /proc/self/limits."""
    found: dict[str, list[str]] = {}
    for line in report.splitlines():
        for name, (title, _) in LIMIT_LINES.items():
            if line.startswith(f"Rlimit{name}:"):
                found[name] = line.split(":", 1)[1].split()
            elif line.startswith(title + " ") and name not in found:
                found[name] = line[len(title) :].split()[:2]
    return all(
        found.get(name) == [str(value)] * 2 for name, (_, value) in LIMIT_LINES.items()
    )


def privileges_dropped(status: str, uid: int, gid: int) -> bool:
    """Whether a process's status shows only `uid` and `gid`, no capabilities and no_new_privs.

    `status` is /proc/self/status, optionally followed by a `PrctlNoNewPrivs:` line from `NNP_PROBE`;
    no_new_privs counts as set when either source says so.
    """
    fields = dict(line.split(":", 1) for line in status.splitlines() if ":" in line)
    if (
        fields.get("Uid", "").split() != [str(uid)] * 4
        or fields.get("Gid", "").split() != [str(gid)] * 4
    ):
        return False
    no_new_privs = "1" in (
        fields.get("NoNewPrivs", "").strip(),
        fields.get("PrctlNoNewPrivs", "").strip(),
    )
    if fields.get("Groups", "").split() not in ([], [str(gid)]) or not no_new_privs:
        return (
            False  # neither the status file nor prctl shows no_new_privs: fail closed
        )
    return all(
        int(fields.get(name, "0"), 16) == 0 for name in ("CapPrm", "CapEff", "CapAmb")
    )


def check_sandbox() -> list[str]:
    """Prove the privilege drop before any submitted code runs, with a process started exactly as the server will be.

    Returns:
        Notes for metrics.json: a machine where the server's user can lower its own OOM priority.

    Raises:
        EvaluationError: The unprivileged user is missing, or a process started through the drop keeps
            privileges or could gain them back, or does not run under the server's limits.
    """
    try:
        uid, gid = pwd.getpwnam(RUN_AS).pw_uid, grp.getgrnam(RUN_GROUP).gr_gid
        done = subprocess.run(
            SANDBOX + [sys.executable, "-I", "-c", NNP_PROBE],
            check=False,
            capture_output=True,
            text=True,
            timeout=60,
        )
        if (
            done.returncode != 0
        ):  # this interpreter is not runnable by the user: the status and limits files alone
            done = subprocess.run(
                SANDBOX + ["cat", "/proc/self/status", "/proc/self/limits"],
                check=False,
                capture_output=True,
                text=True,
                timeout=60,
            )
    except (KeyError, OSError, subprocess.SubprocessError) as exc:
        raise EvaluationError(
            "Could not drop privileges; submitted code was not run"
        ) from exc
    if done.returncode != 0 or not privileges_dropped(done.stdout, uid, gid):
        raise EvaluationError("Could not drop privileges; submitted code was not run")
    if not limits_applied(done.stdout):
        raise EvaluationError(
            "Could not limit the server's threads, file size and memory; submitted code was not run"
        )
    if "OomLowered:\t1" in done.stdout:
        return [
            "the server's user can lower its own OOM priority on this machine; the checker raises it again every 50 ms"
        ]
    return []


def seal_submission(source: Path) -> None:
    """Make the submission root's and read-only to the server's user: it cannot keep anything in its own files, and every
    start runs exactly what arrived. Links are not followed."""
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        subprocess.run(
            ["chown", "-R", "root:root", str(source)],
            check=False,
            capture_output=True,
            timeout=600,
        )
        subprocess.run(
            ["chmod", "-R", "a+rX,go-w", str(source)],
            check=False,
            capture_output=True,
            timeout=600,
        )


def become_reaper() -> None:
    """Adopt the server's orphaned helpers (PR_SET_CHILD_SUBREAPER), so they can be reaped after they are killed."""
    with contextlib.suppress(Exception):
        import ctypes

        ctypes.CDLL(None, use_errno=True).prctl(36, 1, 0, 0, 0)


class Progress:
    """What the check has decided so far, shared with its caller: if the check itself overruns, the
    caller publishes the reward from here, with a note, and the sessions not yet decided count as not matched."""

    def __init__(self) -> None:
        self.started = time.monotonic()
        self.ballast: Ballast | None = None  # given back by a caller that stops waiting
        self.metrics: dict[str, Any] | None = None
        self.themes: list[list[str]] = []
        self.ids: list[str] = []
        self.results: list[dict[str, Any] | None] = []

    def summary(self, note: str) -> dict[str, Any] | None:
        """The reward and its breakdown from what is decided now, with `note`; None when the sessions were never read."""
        if self.metrics is None:
            return None
        decided = list(self.results)
        results = [
            found or not_played(themes, session_id, LATE)
            for found, themes, session_id in zip(decided, self.themes, self.ids)
        ]
        return tally(
            dict(self.metrics, notes=list(self.metrics["notes"]) + [note]),
            self.themes,
            results,
            self.started,
        )


def tally(
    metrics: dict[str, Any],
    themes: list[list[str]],
    results: list[dict[str, Any]],
    started: float,
) -> dict[str, Any]:
    """The reward and its breakdown: for each theme the share of its units matched, weighted by THEME_WEIGHTS. The unit
    counts come from the private sessions alone, so a unit not played counts as not matched."""
    metrics = dict(metrics, notes=list(metrics["notes"]))
    metrics["by_theme"] = {
        name: {"total": value["total"], "matched": 0, "weight": THEME_WEIGHTS[name]}
        for name, value in metrics["by_theme"].items()
    }
    metrics["sessions_matched"] = metrics["units_matched"] = 0
    for names, result in zip(themes, results):
        metrics["sessions_matched"] += result["matched"]
        for name, verdict in zip(names, result["units"]):
            metrics["units_matched"] += verdict
            metrics["by_theme"][name]["matched"] += verdict
    metrics["unfinished"] = sum(1 for result in results if result["reason"] == LATE)
    if metrics["unfinished"]:
        metrics["notes"].append(
            f"the replay reached its time limit of {DEADLINE_SEC} seconds; "
            f"{metrics['unfinished']} sessions were not played to the end"
        )
    weight = sum(THEME_WEIGHTS[name] for name in metrics["by_theme"])
    reward = sum(
        THEME_WEIGHTS[name] * value["matched"] / value["total"]
        for name, value in metrics["by_theme"].items()
        if value["total"]
    )
    metrics["reward"] = round(min(1.0, max(0.0, reward / weight)), 6) if weight else 0.0
    metrics["elapsed_sec"] = round(time.monotonic() - started, 1)
    metrics["results"] = (
        results  # per-session diagnostics, written by the caller after the reward
    )
    return metrics


def evaluate(
    source: Path,
    session_path: Path,
    work: Path,
    output: Path,
    sandbox: bool = True,
    progress: Progress | None = None,
) -> dict[str, Any]:
    """Grade the server in `source` against the sessions in `session_path`.

    Args:
        source: The submitted /app/server directory.
        session_path: Private sessions with the reference answers.
        work: Scratch directory.
        output: Directory for diagnostic files.
        sandbox: Run the server as the unprivileged user (off only in development checks).
        progress: Where the results go as they are decided, for a caller that may have to stop waiting.

    Returns:
        The reward and its breakdown.

    Raises:
        EvaluationError: The private sessions are unreadable, privileges cannot be dropped, or the machine has too
            little disk before the server starts.
    """
    progress = progress or Progress()
    clock = Clock(DEADLINE_SEC)
    candidate: Candidate | None = None
    log: LogCapture | None = None
    ballast: Ballast | None = None
    guard: Guard | None = None
    stats = Stats()
    try:
        corpus = Corpus(session_path)
        themes = corpus.themes
        total = sum(len(names) for names in themes)
        by_theme = {
            name: {"total": sum(names.count(name) for names in themes), "matched": 0}
            for name in sorted({n for ns in themes for n in ns})
        }
        metrics: dict[str, Any] = {
            "units_total": total,
            "units_matched": 0,
            "reward": 0.0,
            "sessions_total": len(corpus),
            "sessions_matched": 0,
            "restarts": 0,
            "planned_restarts": 0,
            "retried": 0,
            "retried_units": 0,
            "unfinished": 0,
            "notes": [],
            "by_theme": by_theme,
            "alone": sum(corpus.alone),
        }
        progress.themes, progress.ids, progress.results = (
            themes,
            corpus.ids,
            [None] * len(corpus),
        )
        progress.metrics = metrics
        if sandbox:
            metrics["notes"] += check_sandbox()
            become_reaper()
            metrics["grader_oom_score_adj"] = protect_grader()
        runner = source / "run"
        if source.is_symlink() or not source.is_dir():
            metrics["notes"].append(
                "/app/server did not arrive: it is missing, or it could not be copied from the machine it was built on"
            )
            results = [
                not_played(themes[i], corpus.ids[i], "no server to run")
                for i in range(len(corpus))
            ]
        elif not runner.is_file() or not os.access(runner, os.X_OK):
            metrics["notes"].append("/app/server/run is missing or not executable")
            results = [
                not_played(themes[i], corpus.ids[i], "no server to run")
                for i in range(len(corpus))
            ]
        else:
            stripped = strip_set_id(source)
            if stripped:
                metrics["notes"].append(
                    f"set-user-id or set-group-id bits were removed from {stripped} submitted files"
                )
            work.mkdir(parents=True, exist_ok=True)
            os.chmod(work, 0o755)
            if sandbox:
                seal_submission(source)
                ballast = progress.ballast = Ballast(work / "ballast")
            for path in (
                work,
                output,
            ):  # the checker needs room here: a machine that has none is not the server's fault
                free = free_bytes(path)
                if free is not None and free < DISK_RESERVE:
                    raise EvaluationError(
                        f"The machine has less than {DISK_RESERVE >> 20} MiB free on {path} before the server starts"
                    )
            log = LogCapture()
            candidate = Candidate(source, work, log, sandbox, clock)
            meter = make_meter(
                candidate
            )  # its baseline is what is in use before the server starts
            guard = Guard(candidate, [work, output, Path("/tmp")], meter)
            for path, free in guard.start_free.items():
                if path in guard.unwritable:
                    metrics["notes"].append(
                        f"{path} is on a filesystem the server cannot write, so it is not watched"
                    )
                elif free is None:
                    metrics["notes"].append(
                        f"{path} reports no size, so its free space is not watched"
                    )
                elif free < DISK_RESERVE:
                    metrics["notes"].append(
                        f"{path} had {free >> 20} MiB free before the server started, so it is not watched"
                    )
            metrics["memory_measure"] = f"{meter.kind} {meter.source}".strip()
            if candidate.start():
                results = play_all(
                    candidate, corpus, clock, metrics, stats, progress.results
                )
            else:
                metrics["notes"].append(
                    f"the server did not answer GET /api/health within {START_SEC} seconds"
                )
                results = [
                    not_played(themes[i], corpus.ids[i], "the server did not start")
                    for i in range(len(corpus))
                ]
    finally:
        clock.stop()
        if guard is not None:
            guard.stop()
        if candidate is not None:
            candidate.stop()
            if candidate.group is not None:
                candidate.group.remove()
        if log is not None:
            log.close(output / "server.log")
        if ballast is not None:
            ballast.release()  # room for the results however full the server left the disk
    if candidate is not None:
        metrics["restarts"], metrics["planned_restarts"] = (
            candidate.restarts,
            candidate.planned,
        )
        metrics["server_peak_memory_kb"] = candidate.peak_memory
        if candidate.failed_starts >= START_FAILURES:
            metrics["notes"].append(
                f"the server stopped and did not come back after {START_FAILURES} restarts in a row"
            )
        if candidate.halted:
            stopped = sum(
                1 for result in results if result["reason"] == candidate.halted
            )
            metrics["notes"].append(
                f"{candidate.halted}; {stopped} sessions were not played to the end"
            )
    if guard is not None:
        metrics["free_space_mib"] = guard.free_now()
        metrics["server_peak_held_mib"] = guard.meter.peak >> 20
    metrics.update(stats.report())
    return tally(metrics, themes, results, progress.started)
