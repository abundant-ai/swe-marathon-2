"""Run the submitted controller program on one session, one line at a time.

The program is started fresh for every session, as an unprivileged lane user, with no network,
resource limits and its own scratch folder. The runner writes one input line, then reads frames
until a final frame arrives. Before the next line is written it reads anything more the program
wrote: bytes already read past the final frame, and anything that arrives within SETTLE seconds
(read until the output is quiet). Such output belongs to the step just answered, which then does
not match (EXTRA_OUTPUT is appended to its block), and is discarded so the next step is judged on
its own output. The SETTLE wait is the runner's, so it extends the session's allowance. A session
ends early when the program exits, sends a malformed frame, is too slow, or fills the disk;
unanswered steps never match.

After the last line's final frame the runner checks how the program ends, before it forces
anything: nothing may be left on standard output, the program must exit within EOF_GRACE seconds
of its input closing, and no process of the lane user may outlive it. The end is recorded as
eof-clean, eof-extra-output, eof-no-exit or eof-left-process.

After every session each thread group that holds a task of the lane user is stopped and killed,
round after round, until none is left (a group whose leader has exited while its other threads
run counts as alive), the lane user's System V IPC objects are removed, and the zombies left to
the checker (it adopts orphaned descendants) are reaped. A lane that cannot do this, cannot make
the session an empty scratch folder, or cannot start the program at all, raises LaneFault: that
is the checker's failure, never the program's.
"""

from __future__ import annotations

import ctypes
import os
import pwd
import select
import signal
import subprocess
import tempfile
import time

from .score import EXTRA_OUTPUT, is_final, is_intermediate

PROGRAM = "/app/emu/run"
START_ALLOWANCE = (
    3.0  # seconds for the program to start, on top of the per-line allowance
)
PER_LINE = 0.040  # seconds of session allowance per input line
PER_RESPONSE = 2.0  # seconds for any single response block
EOF_GRACE = 2.0  # seconds for the program to exit once its input ends
# seconds of quiet output after a final frame before the next line is written
SETTLE = 0.002
MAX_FRAME = 4096
MAX_FRAMES = 256
AS_LIMIT = 1536 * 1024 * 1024
NPROC_LIMIT = 64
FSIZE_LIMIT = 64 * 1024 * 1024
NOFILE_LIMIT = 1024
SCRATCH_ROOT = "/var/tmp/emu"
ASIDE = (
    "/var/tmp/emu/.aside"  # root-only; scratch folders that would not delete go here
)
CLEAN_TIMEOUT = 10.0  # seconds for deleting a scratch folder before it is renamed aside
RM = ("/bin/rm", "-rf", "--one-file-system", "--")
PROC = "/proc"
SWEEP_ROUNDS = 60
STDERR_KEEP = 4096
# A session is stopped for the disk only when it is the cause: free space (or free inodes) is
# under the floor and has fallen by more than the margin since the session started.
MIN_FREE_BYTES = 256 * 1024 * 1024
DROP_BYTES = 64 * 1024 * 1024
MIN_FREE_INODES = 2000
DROP_INODES = 1000
DISK_CHECK = 0.25  # seconds between free-space checks during a session
IPC_RMID = 0
IPC_TABLES = (("shm", "shmid"), ("msg", "msqid"), ("sem", "semid"))
IPC_UNREAD: set[str] = (
    set()
)  # tables whose layout this kernel does not show as expected


class LaneFault(Exception):
    """The lane could not start, sweep or clean up after a session."""


def _fields(path: str) -> dict[bytes, bytes]:
    with open(path, "rb") as f:
        return dict(line.split(b":", 1) for line in f if b":" in line)


def lane_groups(uid: int) -> list[tuple[int, bool, int]]:
    """(thread group id, alive, parent pid) for every thread group that holds a task carrying the
    user id (real, effective, saved or file-system). A group is alive when one of those tasks is
    not a zombie, so a group whose leader has exited while its other threads run is alive."""
    out = []
    try:
        names = os.listdir(PROC)
    except OSError:
        return out
    for name in names:
        if not name.isdigit():
            continue
        try:
            tids = os.listdir(f"{PROC}/{name}/task")
        except OSError:
            continue
        carried = alive = False
        ppid = 0
        for tid in tids:
            try:
                fields = _fields(f"{PROC}/{name}/task/{tid}/status")
                uids = [int(x) for x in fields[b"Uid"].split()]
                state = fields[b"State"].strip()
                parent = int(fields[b"PPid"].strip())
            except (OSError, ValueError, KeyError):
                continue
            if uid not in uids:
                continue
            carried = True
            ppid = ppid or parent
            if not state.startswith((b"Z", b"X")):
                alive = True
        if carried:
            out.append((int(name), alive, ppid))
    return out


def sweep_uid(uid: int, keep: int | None = None) -> bool:
    """Stop, then kill, every live thread group of one lane user, round after round, until none
    is left; reap the zombies the checker was left as parent of. `keep` is the session's own
    child, which its Popen object reaps. True when no live group is left."""
    me = os.getpid()
    for _ in range(SWEEP_ROUNDS):
        groups = lane_groups(uid)
        for tgid, alive, ppid in groups:
            if not alive and ppid == me and tgid != keep:
                try:
                    os.waitpid(tgid, os.WNOHANG)
                except ChildProcessError:
                    pass
        live = [tgid for tgid, alive, _ in groups if alive]
        if not live:
            return True
        for sig in (signal.SIGSTOP, signal.SIGKILL):
            for tgid in live:
                try:
                    os.kill(tgid, sig)
                except OSError:
                    pass
        time.sleep(0.02)
    return not any(alive for _, alive, _ in lane_groups(uid))


def _ipc_rmid(table: str, ident: int) -> bool:
    libc = ctypes.CDLL(None, use_errno=True)
    if table == "shm":
        rc = libc.shmctl(ctypes.c_int(ident), ctypes.c_int(IPC_RMID), None)
    elif table == "msg":
        rc = libc.msgctl(ctypes.c_int(ident), ctypes.c_int(IPC_RMID), None)
    else:
        rc = libc.semctl(ctypes.c_int(ident), ctypes.c_int(0), ctypes.c_int(IPC_RMID))
    return rc == 0 or ctypes.get_errno() in (22, 43)  # EINVAL, EIDRM: already gone


def remove_ipc(uid: int) -> int:
    """Remove every System V shared-memory segment, message queue and semaphore set that the
    lane user owns or created. Raises LaneFault when one cannot be removed."""
    removed = 0
    for table, id_col in IPC_TABLES:
        try:
            with open(f"{PROC}/sysvipc/{table}") as f:
                rows = f.read().split("\n")
        except OSError:
            continue
        head = rows[0].split()
        try:
            i_id, i_uid, i_cuid = (
                head.index(id_col),
                head.index("uid"),
                head.index("cuid"),
            )
        except ValueError:
            IPC_UNREAD.add(table)
            continue
        for row in rows[1:]:
            cols = row.split()
            if len(cols) <= max(i_id, i_uid, i_cuid):
                continue
            if uid not in (int(cols[i_uid]), int(cols[i_cuid])):
                continue
            if not _ipc_rmid(table, int(cols[i_id])):
                raise LaneFault(f"cannot remove System V {table} {cols[i_id]}")
            removed += 1
    return removed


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


def clean_folder(path: str) -> bool:
    """Delete a folder without following links, within CLEAN_TIMEOUT seconds, or rename it into
    the root-only ASIDE folder. Never raises; True when the path no longer exists."""
    if not os.path.lexists(path):
        return True
    try:
        subprocess.run(
            [*RM, path],
            check=False,
            timeout=CLEAN_TIMEOUT,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        pass
    if not os.path.lexists(path):
        return True
    try:
        os.makedirs(ASIDE, mode=0o700, exist_ok=True)
        os.chmod(ASIDE, 0o700)
        os.rename(
            path, os.path.join(ASIDE, f"{os.path.basename(path)}.{time.monotonic_ns()}")
        )
    except OSError:
        return False
    return not os.path.lexists(path)


class Lane:
    def __init__(self, user: str):
        pw = pwd.getpwnam(user)
        self.user = user
        self.uid = pw.pw_uid
        self.gid = pw.pw_gid
        self.scratch = os.path.join(SCRATCH_ROOT, user)
        self.cwd = "/app/emu"
        self.last_stderr = b""

    def command(self, program: str = PROGRAM) -> list[str]:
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
            program,
        ]

    def kill_all(self, keep: int | None = None):
        """Sweep the lane user and remove its IPC objects; LaneFault when a task survives."""
        if not sweep_uid(self.uid, keep):
            raise LaneFault(
                f"{self.user}: tasks still alive after {SWEEP_ROUNDS} sweeps"
            )
        remove_ipc(self.uid)

    def leftover(self, proc: subprocess.Popen) -> bool:
        """True when a process of the lane user outlived the program (which has exited)."""
        return any(alive for _, alive, _ in lane_groups(self.uid))

    def _fresh_scratch(self) -> bool:
        """An empty scratch folder owned by the lane user; False when one cannot be made."""
        if not clean_folder(self.scratch):
            return False
        try:
            os.makedirs(self.scratch, mode=0o700, exist_ok=True)
            os.chown(self.scratch, self.uid, self.gid)
            os.chmod(self.scratch, 0o700)
        except OSError:
            return False
        return True

    def _drain(self, buf: bytes, out_fd: int, until: float) -> tuple[bool, float]:
        """After a final frame: whether the program wrote anything more (already read into buf,
        or arriving before its output has been quiet for SETTLE seconds, read until `until`), and
        the quiet time waited when it wrote nothing (the runner's own wait)."""
        extra = bool(buf)
        quiet = 0.0
        while True:
            now = time.monotonic()
            if now >= until:
                break
            ready, _, _ = select.select([out_fd], [], [], min(SETTLE, until - now))
            if not ready:
                if not extra:
                    quiet = time.monotonic() - now
                break
            chunk = os.read(out_fd, 65536)
            if not chunk:
                break  # its output closed; the next step sees the end
            extra = True
        return extra, quiet

    def _finish(self, proc: subprocess.Popen, extra: bool, out_fd: int) -> str:
        """How the program ends once every line is answered: close its input, give it EOF_GRACE
        seconds to exit while reading anything more it writes, then look for processes it left.
        `extra` is True when it wrote past the last block's final frame."""
        try:
            proc.stdin.close()
        except OSError:
            pass
        deadline = time.monotonic() + EOF_GRACE
        out_open = True
        exited = False
        while True:
            if proc.poll() is not None:
                exited = True
                if not out_open:
                    break
            left = deadline - time.monotonic()
            if left <= 0:
                break
            if not out_open:
                time.sleep(min(left, 0.01))
                continue
            ready, _, _ = select.select([out_fd], [], [], min(left, 0.05))
            if ready:
                chunk = os.read(out_fd, 65536)
                if chunk:
                    extra = True
                else:
                    out_open = False
            elif exited:
                break
        if extra:
            return "eof-extra-output"
        if not exited:
            return "eof-no-exit"
        if self.leftover(proc):
            return "eof-left-process"
        return "eof-clean"

    def run(
        self, inputs: list[str], program: str = PROGRAM, keep_stderr: bool = False
    ) -> tuple[list[list[str] | None], str]:
        """Return the answered blocks (None for steps without a full answer) and how it ended.
        Raises LaneFault (or OSError) when the lane itself fails."""
        answered: list[list[str] | None] = [None] * len(inputs)
        self.last_stderr = b""
        if not self._fresh_scratch():
            raise LaneFault(f"{self.user}: cannot make an empty scratch folder")
        disk_at_start = disk_free(self.scratch)
        env = {
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "HOME": self.scratch,
            "TMPDIR": self.scratch,
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
        }
        # the wrapper's error output, kept only for the lane check: an unnamed file of the checker
        err_file = tempfile.TemporaryFile() if keep_stderr else None  # noqa: SIM115 - closed below
        try:
            proc = subprocess.Popen(
                self.command(program),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=err_file if err_file is not None else subprocess.DEVNULL,
                cwd=self.cwd,
                env=env,
                start_new_session=True,
                close_fds=True,
            )
        except OSError as e:
            if err_file is not None:
                err_file.close()
            raise LaneFault(f"{self.user}: cannot start the lane wrapper: {e}") from e
        end = None
        out_fd = proc.stdout.fileno()
        buf = b""
        last_extra = False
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
                    if end is not None or done:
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
                    extra, quiet = self._drain(
                        buf, out_fd, min(deadline, time.monotonic() + PER_RESPONSE)
                    )
                    buf = b""
                    deadline += quiet
                    answered[i] = frames + [EXTRA_OUTPUT] if extra else frames
                    last_extra = extra
                if end is not None:
                    break
            if end is None:
                end = self._finish(proc, last_extra, out_fd)
        finally:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
            try:
                self.kill_all(keep=proc.pid)
            finally:
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    pass
                for stream in (proc.stdin, proc.stdout):
                    try:
                        stream.close()
                    except OSError:
                        pass
                if err_file is not None:
                    try:
                        err_file.seek(0)
                        self.last_stderr = err_file.read(STDERR_KEEP)
                    except OSError:
                        pass
                    err_file.close()
                clean_folder(self.scratch)
            self.kill_all(keep=proc.pid if proc.returncode is None else None)
        return answered, end
