"""Run the delivered game as an unprivileged user and exchange sessions with it."""

import contextlib
import os
import pwd
import signal
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

from .contracts import EvaluationError

RUN_AS = "player"
ENVIRONMENT = {
    "PATH": "/usr/local/bin:/usr/bin:/bin",
    "LC_ALL": "C.UTF-8",
    "LANG": "C.UTF-8",
    "JAX_PLATFORMS": "cpu",
    "JAX_ENABLE_X64": "0",
    "PYTHONDONTWRITEBYTECODE": "1",
}


class PlayerFailure(Exception):
    """The delivered game stopped, stalled or broke the exchange."""


def seal(game: Path) -> None:
    """Make the delivered directory root-owned, readable and free of set-id bits.

    Args:
        game: The delivered directory.

    Raises:
        EvaluationError: The directory could not be sealed.
    """
    for command in (
        ["chown", "-R", "-h", "root:root", str(game)],
        ["chmod", "-R", "a+rX,go-w,u-s,g-s", str(game)],
    ):
        done = subprocess.run(command, capture_output=True, check=False, timeout=600)
        if done.returncode:
            raise EvaluationError(
                f"could not seal the delivered directory: {command[0]}"
            )


def end_user_processes(user: str = RUN_AS) -> None:
    """Kill every process of the sandbox user."""
    uid = pwd.getpwnam(user).pw_uid
    for entry in Path("/proc").iterdir():
        if entry.name.isdigit():
            with contextlib.suppress(OSError, ValueError):
                if entry.stat().st_uid == uid:
                    os.kill(int(entry.name), signal.SIGKILL)


class Player:
    """One sandboxed process holding the delivered game."""

    def __init__(
        self, game: Path, runner: Path, scratch: Path, log: Path, start_seconds: float
    ) -> None:
        """Start the process and wait for it to import the delivered module.

        Args:
            game: The sealed delivered directory.
            runner: The session runner script.
            scratch: A directory the sandbox user may write to.
            log: File that receives the process's output.
            start_seconds: Time allowed for the import.

        Raises:
            EvaluationError: The privilege drop did not hold.
            PlayerFailure: The process did not come up in time.
        """
        sys.path.insert(0, str(runner.parent))
        from runner import receive, send

        self._send, self._receive = send, receive
        user = pwd.getpwnam(RUN_AS)
        home = scratch / "home"
        for folder in (scratch, home, scratch / "tmp"):
            folder.mkdir(parents=True, exist_ok=True)
            os.chown(folder, user.pw_uid, user.pw_gid)
        to_child, self._outbound = os.pipe()
        self._inbound, from_child = os.pipe()
        self.problem = ""
        self._log = log.open("ab")
        self._process = subprocess.Popen(
            [
                "setpriv",
                f"--reuid={RUN_AS}",
                f"--regid={RUN_AS}",
                "--clear-groups",
                "--no-new-privs",
                "/usr/local/bin/python",
                "-I",
                "-B",
                str(runner),
                str(game),
                "game",
                str(to_child),
                str(from_child),
            ],
            pass_fds=(to_child, from_child),
            env={**ENVIRONMENT, "HOME": str(home), "TMPDIR": str(scratch / "tmp")},
            cwd=str(game),
            stdin=subprocess.DEVNULL,
            stdout=self._log,
            stderr=self._log,
            start_new_session=True,
        )
        os.close(to_child)
        os.close(from_child)
        self._requests = os.fdopen(self._outbound, "wb")
        self._replies = os.fdopen(self._inbound, "rb")
        header, _ = self._wait(start_seconds)
        self._check_identity(user.pw_uid)
        self.ready = bool(header.get("ready"))
        self.problem = str(header.get("problem", ""))[:500]

    def _check_identity(self, uid: int) -> None:
        """Confirm the process runs as the sandbox user and cannot regain privileges."""
        try:
            status = Path(f"/proc/{self._process.pid}/status").read_text()
        except OSError:
            return
        fields = dict(line.split(":", 1) for line in status.splitlines() if ":" in line)
        uids = fields.get("Uid", "").split()
        if uids and any(int(v) != uid for v in uids):
            self.stop()
            raise EvaluationError(
                "the delivered game was not confined to the sandbox user"
            )
        if fields.get("NoNewPrivs", "1").strip() != "1":
            self.stop()
            raise EvaluationError("the sandbox can regain privileges")

    def _wait(self, seconds: float) -> tuple[dict, bytes]:
        """Read one reply within a time limit."""
        box: dict[str, Any] = {}

        def read() -> None:
            try:
                box["reply"] = self._receive(self._replies)
            except BaseException as exc:  # noqa: BLE001 - handed to the caller
                box["error"] = exc

        reader = threading.Thread(target=read, daemon=True)
        reader.start()
        reader.join(max(1.0, seconds))
        if "reply" in box:
            return box["reply"]
        self.stop()
        raise PlayerFailure(
            "no reply in time" if reader.is_alive() else "the process ended"
        )

    def ask(
        self, levels: list[dict], ops: list[list], seconds: float
    ) -> tuple[Any, bytes]:
        """Run one session.

        Args:
            levels: Levels of the session.
            ops: Calls to make.
            seconds: Time allowed.

        Returns:
            The per-call results and the raw frame bytes.

        Raises:
            PlayerFailure: The process stalled, ended or replied with a malformed message.
        """
        try:
            self._send(self._requests, {"levels": levels, "ops": ops})
        except (OSError, ValueError) as exc:
            self.stop()
            raise PlayerFailure("the process ended") from exc
        header, payload = self._wait(seconds)
        if not isinstance(header, dict):
            self.stop()
            raise PlayerFailure("malformed reply")
        return header.get("results"), payload

    def stop(self) -> None:
        """Kill the process and everything it started."""
        with contextlib.suppress(OSError, ProcessLookupError):
            os.killpg(self._process.pid, signal.SIGKILL)
        with contextlib.suppress(Exception):
            self._process.wait(timeout=10)
        for stream in (getattr(self, "_requests", None), self._log):
            with contextlib.suppress(Exception):
                if stream is not None:
                    stream.close()
