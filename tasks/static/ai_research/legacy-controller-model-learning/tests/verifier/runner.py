"""Run the submitted controller program on one session, one line at a time.

The program is started fresh for every session, as an unprivileged lane user, with no network,
resource limits and its own scratch folder. The runner writes one input line, then reads frames
until a final frame arrives; only then is the next line written. A session ends early when the
program exits, sends a malformed frame, or is too slow; unanswered steps never match.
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
AS_LIMIT = 2 * 1024 * 1024 * 1024
NPROC_LIMIT = 64
SCRATCH_ROOT = "/var/tmp/emu"


def kill_uid(uid: int):
    """Kill every process of one lane user, repeatedly, until none is left."""
    for _ in range(20):
        found = False
        for name in os.listdir("/proc"):
            if not name.isdigit():
                continue
            try:
                with open(f"/proc/{name}/status", "rb") as f:
                    for line in f:
                        if line.startswith(b"Uid:"):
                            if int(line.split()[1]) == uid:
                                found = True
                                os.kill(int(name), signal.SIGKILL)
                            break
            except (OSError, ValueError, IndexError):
                continue
        if not found:
            return
        time.sleep(0.02)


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
            "--core=0",
            "--",
            PROGRAM,
        ]

    def kill_all(self):
        kill_uid(self.uid)

    def _fresh_scratch(self):
        shutil.rmtree(self.scratch, ignore_errors=True)
        os.makedirs(self.scratch, mode=0o700)
        os.chown(self.scratch, self.uid, self.gid)

    def run(self, inputs: list[str]) -> tuple[list[list[str] | None], str]:
        """Return the answered blocks (None for steps without a full answer) and how it ended."""
        self._fresh_scratch()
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
                    wait = step_deadline - time.monotonic()
                    if wait <= 0:
                        end = f"slow-at-{i}"
                        break
                    ready, _, _ = select.select([out_fd], [], [], wait)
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
            self.kill_all()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
            for stream in (proc.stdin, proc.stdout):
                try:
                    stream.close()
                except OSError:
                    pass
            shutil.rmtree(self.scratch, ignore_errors=True)
        return answered, end
