"""Run the submitted controller program on one session, one line at a time.

The program is started fresh for every session, as an unprivileged lane user, with no network,
resource limits and its own scratch folder. The runner writes one input line, then reads frames
until a final frame arrives; only then is the next line written. A session ends early when the
program exits, sends a malformed frame, is too slow, or fills the disk; unanswered steps never
match. After a session every process of the lane user is killed, and the ones that were left to
the checker (it adopts orphaned descendants) are reaped, so none counts against the next session.
"""

from __future__ import annotations

import os
import pwd
import select
import shutil
import signal
import subprocess
import time

from .score import is_final, is_intermediate

PROGRAM = "/app/emu/run"
START_ALLOWANCE = (
    3.0  # seconds for the program to start, on top of the per-line allowance
)
PER_LINE = 0.040  # seconds of session allowance per input line
PER_RESPONSE = 2.0  # seconds for any single response block
MAX_FRAME = 4096
MAX_FRAMES = 256
AS_LIMIT = 1536 * 1024 * 1024
NPROC_LIMIT = 64
FSIZE_LIMIT = 64 * 1024 * 1024
NOFILE_LIMIT = 1024
SCRATCH_ROOT = "/var/tmp/emu"
# A session is stopped for the disk only when it is the cause: free space (or free inodes) is
# under the floor and has fallen by more than the margin since the session started.
MIN_FREE_BYTES = 256 * 1024 * 1024
DROP_BYTES = 64 * 1024 * 1024
MIN_FREE_INODES = 2000
DROP_INODES = 1000
DISK_CHECK = 0.25  # seconds between free-space checks during a session


def _lane_processes(uid: int):
    """(pid, is_zombie, parent pid) for every process of one user."""
    out = []
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        try:
            with open(f"/proc/{name}/status", "rb") as f:
                fields = dict(line.split(b":", 1) for line in f if b":" in line)
            if int(fields[b"Uid"].split()[1]) != uid:
                continue
            zombie = fields[b"State"].strip().startswith(b"Z")
            out.append((int(name), zombie, int(fields[b"PPid"].strip())))
        except (OSError, ValueError, KeyError, IndexError):
            continue
    return out


def kill_uid(uid: int, keep: int | None = None):
    """Kill every live process of one lane user, repeatedly, until none is left, and reap the
    zombies the checker was left as parent of. `keep` is the session's own child, which its
    Popen object reaps."""
    me = os.getpid()
    for _ in range(20):
        live = False
        for pid, zombie, ppid in _lane_processes(uid):
            if zombie:
                if ppid == me and pid != keep:
                    try:
                        os.waitpid(pid, os.WNOHANG)
                    except ChildProcessError:
                        pass
                continue
            live = True
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
        if not live:
            return
        time.sleep(0.02)


def disk_free(path: str) -> tuple[int, int] | None:
    """Free bytes and free inodes (-1 when the file system does not count inodes)."""
    try:
        st = os.statvfs(path)
    except OSError:
        return None
    return st.f_bavail * st.f_frsize, (st.f_favail if st.f_files > 0 else -1)


def disk_low(path: str, start: tuple[int, int] | None) -> bool:
    now = disk_free(path)
    if now is None or start is None:
        return False
    (b0, i0), (b1, i1) = start, now
    if b1 < MIN_FREE_BYTES and b0 - b1 > DROP_BYTES:
        return True
    return 0 <= i1 < MIN_FREE_INODES and i0 - i1 > DROP_INODES


class Lane:
    def __init__(self, user: str):
        pw = pwd.getpwnam(user)
        self.user = user
        self.uid = pw.pw_uid
        self.gid = pw.pw_gid
        self.scratch = os.path.join(SCRATCH_ROOT, user)
        self.cwd = "/app/emu"

    def command(self) -> list[str]:
        return [
            "/usr/bin/setpriv",
            f"--reuid={self.uid}",
            f"--regid={self.gid}",
            "--clear-groups",
            "--no-new-privs",
            "--",
            "/usr/bin/prlimit",
            f"--as={AS_LIMIT}",
            f"--nproc={NPROC_LIMIT}",
            f"--fsize={FSIZE_LIMIT}",
            f"--nofile={NOFILE_LIMIT}",
            "--core=0",
            "--",
            PROGRAM,
        ]

    def kill_all(self, keep: int | None = None):
        kill_uid(self.uid, keep)

    def _fresh_scratch(self):
        shutil.rmtree(self.scratch, ignore_errors=True)
        os.makedirs(self.scratch, mode=0o700)
        os.chown(self.scratch, self.uid, self.gid)

    def run(self, inputs: list[str]) -> tuple[list[list[str] | None], str]:
        """Return the answered blocks (None for steps without a full answer) and how it ended."""
        self._fresh_scratch()
        disk_at_start = disk_free(self.scratch)
        env = {
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "HOME": self.scratch,
            "TMPDIR": self.scratch,
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
        }
        answered: list[list[str] | None] = [None] * len(inputs)
        try:
            proc = subprocess.Popen(
                self.command(),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                cwd=self.cwd,
                env=env,
                start_new_session=True,
                close_fds=True,
            )
        except OSError:
            return answered, "start-failed"
        end = "complete"
        out_fd = proc.stdout.fileno()
        buf = b""
        deadline = time.monotonic() + START_ALLOWANCE + PER_LINE * len(inputs)
        next_disk_check = 0.0
        try:
            for i, line in enumerate(inputs):
                try:
                    proc.stdin.write(line.encode("ascii") + b"\n")
                    proc.stdin.flush()
                except (BrokenPipeError, OSError):
                    end = f"closed-at-{i}"
                    break
                frames: list[str] = []
                step_deadline = min(
                    deadline,
                    time.monotonic()
                    + PER_RESPONSE
                    + (START_ALLOWANCE if i == 0 else 0.0),
                )
                done = False
                while not done:
                    while b"\n" in buf:
                        raw, buf = buf.split(b"\n", 1)
                        if len(raw) > MAX_FRAME:
                            end = f"malformed-at-{i}"
                            break
                        try:
                            frame = raw.decode("ascii")
                        except UnicodeDecodeError:
                            end = f"malformed-at-{i}"
                            break
                        frames.append(frame)
                        if is_final(frame):
                            done = True
                            break
                        if not is_intermediate(frame) or len(frames) > MAX_FRAMES:
                            end = f"malformed-at-{i}"
                            break
                    if end != "complete" or done:
                        break
                    if len(buf) > MAX_FRAME:
                        end = f"malformed-at-{i}"
                        break
                    now = time.monotonic()
                    wait = step_deadline - now
                    if wait <= 0:
                        end = f"slow-at-{i}"
                        break
                    if now >= next_disk_check:
                        next_disk_check = now + DISK_CHECK
                        if disk_low(self.scratch, disk_at_start):
                            end = f"disk-at-{i}"
                            break
                    ready, _, _ = select.select([out_fd], [], [], min(wait, DISK_CHECK))
                    if not ready:
                        continue
                    chunk = os.read(out_fd, 65536)
                    if not chunk:
                        end = f"exited-at-{i}"
                        break
                    buf += chunk
                if done:
                    answered[i] = frames
                if end != "complete":
                    break
        finally:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
            self.kill_all(keep=proc.pid)
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
            self.kill_all(keep=proc.pid if proc.returncode is None else None)
            for stream in (proc.stdin, proc.stdout):
                try:
                    stream.close()
                except OSError:
                    pass
            shutil.rmtree(self.scratch, ignore_errors=True)
        return answered, end
