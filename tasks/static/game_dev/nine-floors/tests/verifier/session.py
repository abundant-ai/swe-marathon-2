"""Start the player under a distinct UID and keep grading material out of its process."""

import hashlib
import json
import os
import shutil
import signal
import socket
import struct
import subprocess
import tempfile
import time
from pathlib import Path
from types import TracebackType
from typing import BinaryIO, Self

import jax
import numpy as np
from expedition.state import EnvState
from worker import read_state, state_layout, write_state


class CandidateError(Exception):
    """The submitted game could not produce the documented response."""


class CompilationError(CandidateError):
    """The single fixed state signature cannot be compiled at any input value."""


class Session:
    """Trusted recorder for a player process which can only supply observations."""

    def __init__(self, logs: Path, mode: str = "scalar") -> None:
        """Lower the public signature as player and run it under a second, clean UID.

        Args:
            logs: Private verifier log for compiler evidence and diagnostics.
            mode: Scalar step or batched scan.

        Raises:
            CompilationError: Submitted code cannot produce an executable with the public ABI.
            RuntimeError: The trusted launcher or clean CPU worker failed.
        """
        self.logs = logs
        self.mode = mode
        self.layout = state_layout()
        start = time.monotonic()
        base_env = {
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "JAX_PLATFORMS": "cpu",
            "JAX_DISABLE_JIT": "0",
            "JAX_ENABLE_X64": "0",
            "JAX_THREEFRY_PARTITIONABLE": "0",
            "JAX_DEFAULT_PRNG_IMPL": "threefry2x32",
            "CUDA_VISIBLE_DEVICES": "",
            "OMP_NUM_THREADS": "1",
            "OPENBLAS_NUM_THREADS": "1",
            "HF_HUB_OFFLINE": "1",
        }
        with (
            tempfile.TemporaryFile() as started,
            tempfile.TemporaryFile() as proposal,
            tempfile.TemporaryFile() as kernel,
            (logs / "player.log").open("ab") as log,
        ):
            exporter = subprocess.Popen(
                [
                    "/usr/bin/setpriv",
                    "--reuid=player",
                    "--regid=player",
                    "--clear-groups",
                    "--no-new-privs",
                    "/usr/bin/prlimit",
                    "--fsize=268435456:268435456",
                    "--",
                    "/usr/local/bin/python",
                    "-IB",
                    "/opt/gamekit/compiler.py",
                    mode,
                ],
                pass_fds=(proposal.fileno(), started.fileno()),
                env={
                    **base_env,
                    "HOME": "/home/player",
                    "GAME_STARTED_FD": str(started.fileno()),
                    "GAME_MODULE_FD": str(proposal.fileno()),
                },
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=log,
                start_new_session=True,
                cwd="/app/game",
            )
            try:
                status = exporter.wait()
            finally:
                try:
                    os.killpg(exporter.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            if os.fstat(started.fileno()).st_size != 1:
                raise RuntimeError(
                    f"The game exporter failed before loading the submission (exit {status}), see player.log"
                )
            if status:
                raise CompilationError(
                    f"The submitted game could not lower the fixed JAX signature (exit {status})."
                )
            size = os.fstat(proposal.fileno()).st_size
            if not 0 < size <= 256 * 1024**2:
                raise CompilationError(
                    "Expected a nonempty StableHLO module within the transfer limit."
                )
            proposal.seek(0)
            shutil.copyfileobj(proposal, kernel)
            kernel.flush()
            kernel.seek(0)
            digest = hashlib.file_digest(kernel, "sha256").hexdigest()
            kernel.seek(0)
            self.sock, child = socket.socketpair()
            self.stream: BinaryIO = self.sock.makefile("rwb")
            try:
                self.process = subprocess.Popen(
                    [
                        "/usr/bin/setpriv",
                        "--reuid=nobody",
                        "--regid=nogroup",
                        "--clear-groups",
                        "--no-new-privs",
                        "/usr/bin/prlimit",
                        "--fsize=4194304:4194304",
                        "--",
                        "/usr/local/bin/python",
                        "-IB",
                        "/opt/gamekit/worker.py",
                    ],
                    pass_fds=(child.fileno(), kernel.fileno()),
                    env={
                        **base_env,
                        "HOME": "/nonexistent",
                        "GAME_FD": str(child.fileno()),
                        "GAME_MODULE_FD": str(kernel.fileno()),
                        "GAME_MODE": mode,
                    },
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=log,
                    start_new_session=True,
                    cwd="/opt/gamekit",
                )
            finally:
                child.close()
        try:
            marker = self.stream.read(1)
            if marker == b"X":
                raise CompilationError(
                    "The independent CPU compiler rejected the submitted numerical program."
                )
            if marker != b"R":
                raise RuntimeError(
                    "Clean CPU execution worker failed to start, see player.log"
                )
        except BaseException:
            self.close()
            raise
        with (logs / "executables.jsonl").open("a") as evidence:
            evidence.write(
                json.dumps(
                    {
                        "mode": mode,
                        "bytes": size,
                        "sha256": digest,
                        "compiler_uid": 65534,
                        "seconds": round(time.monotonic() - start, 3),
                    }
                )
                + "\n"
            )

    def restart(self) -> None:
        """Start a fresh worker after a submission-specific failure in one encounter."""
        self.close()
        self.__init__(self.logs, self.mode)

    def close(self) -> None:
        """Close the recorder and terminate the entire isolated player process group."""
        try:
            self.stream.close()
        except OSError:
            pass
        self.sock.close()
        try:
            os.killpg(self.process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        self.process.wait(timeout=10)

    def __enter__(self) -> Self:
        """Return the open recorder."""
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        """Close the recorder at the end of a sequence, including after a failure.

        Args:
            kind: Type of an exception raised inside the session, if any.
            error: Exception instance, if supplied.
            tb: Traceback attached to that exception.
        """
        self.close()

    def step(
        self, key: jax.Array, state: EnvState, action: int
    ) -> tuple[EnvState, float, bool]:
        """Apply one player action and read bounded observations.

        Args:
            key: Publicly specified independent turn key.
            state: Actual state for this episode.
            action: A game action ID.

        Returns:
            State and scalar feedback supplied by the compiled game.
        """
        try:
            self.stream.write(b"S")
            write_state(self.stream, state, self.layout)
            self.stream.write(struct.pack("<IIi", *map(int, key), action))
            self.stream.flush()
            after = read_state(self.stream, self.layout)
            reward, done = struct.unpack("<f?", self.stream.read(5))
            return after, reward, done
        except (EOFError, OSError, struct.error) as exc:
            raise CandidateError(f"invalid transition: {exc}") from exc

    def batch(
        self, states: list[EnvState], keys: np.ndarray, actions: np.ndarray
    ) -> tuple[list[EnvState], np.ndarray, np.ndarray]:
        """Compile and run a four-turn scan over two independent lanes.

        Args:
            states: Two initial worlds.
            keys: Keys indexed by tick and lane.
            actions: Controls indexed by tick and lane.

        Returns:
            Final worlds and both scalar histories, ordered by tick and lane.
        """
        try:
            self.stream.write(b"B")
            for state in states:
                write_state(self.stream, state, self.layout)
            self.stream.write(
                keys.astype(np.uint32).tobytes() + actions.astype(np.int32).tobytes()
            )
            self.stream.flush()
            worlds = [read_state(self.stream, self.layout) for _ in states]
            rewards = np.frombuffer(self.stream.read(32), np.float32).reshape(4, 2)
            dones = np.frombuffer(self.stream.read(8), np.bool_).reshape(4, 2)
            return worlds, rewards, dones
        except (EOFError, OSError, ValueError) as exc:
            raise CandidateError(f"compiled scan failed: {exc}") from exc
