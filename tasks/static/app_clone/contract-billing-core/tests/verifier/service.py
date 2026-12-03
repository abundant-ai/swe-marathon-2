"""Run the submitted service as an unprivileged user and talk to it over HTTP."""

from __future__ import annotations

import http.client
import json
import os
import pwd
import shutil
import signal
import socket
import subprocess
import threading
import time
from pathlib import Path

RUN_AS, RUN_GROUP = "nobody", "nogroup"
PORT = 8000
REQUEST_SEC = 30  # the brief's bound on any request, a clock move included
START_SEC = 120  # the brief's bound on a (re)start answering its health route
ANSWER_LIMIT = 64 << 20
PROCESS_LIMIT = 4096
FILE_LIMIT = 8 << 30
MEMORY_LIMIT = 6 << 30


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


class Service:
    """The candidate's service: a copy of its tree it cannot change, and a data directory it owns."""

    def __init__(self, source: Path, work: Path):
        self.uid = pwd.getpwnam(RUN_AS).pw_uid
        self.gid = pwd.getpwnam(RUN_AS).pw_gid
        self.root = work / "server"
        self.data = work / "data"
        self.log = work / "service.log"
        if self.root.exists():
            shutil.rmtree(self.root)
        shutil.copytree(source, self.root, symlinks=True)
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
        self.lock = threading.Lock()

    def start(self) -> bool:
        """Start the service and wait for its health route; False when it never answers within START_SEC."""
        self.stop()
        self.starts += 1
        script = self.root / "start.sh"
        if not script.is_file():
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
            "prlimit",
            f"--nproc={PROCESS_LIMIT}",
            f"--fsize={FILE_LIMIT}",
            f"--as={MEMORY_LIMIT}",
            "--",
            "setpriv",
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
        deadline = time.monotonic() + START_SEC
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
        data = (
            raw
            if raw is not None
            else (json.dumps(body).encode() if body is not None else None)
        )
        headers = {"Content-Type": "application/json", "Connection": "close"}
        if key is not None:
            headers["Authorization"] = f"Bearer {key}"
        conn = http.client.HTTPConnection("127.0.0.1", PORT, timeout=timeout)
        started = time.monotonic()
        try:
            conn.request(method, path, body=data, headers=headers)
            answer = conn.getresponse()
            payload = answer.read(ANSWER_LIMIT + 1)
            if time.monotonic() - started > timeout:
                raise NoAnswer("too slow")
        except (OSError, http.client.HTTPException) as exc:
            raise NoAnswer(str(exc)) from None
        finally:
            conn.close()
        if len(payload) > ANSWER_LIMIT:
            return answer.status, None
        try:
            parsed = json.loads(payload.decode("utf-8"))
        except (UnicodeDecodeError, ValueError, RecursionError):
            parsed = None
        return answer.status, parsed
