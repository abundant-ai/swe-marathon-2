"""Route one native client's actual audio to a private supervisor-readable monitor."""

from __future__ import annotations

import os
import pwd
import selectors
import signal
import subprocess
import time
import wave
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from threading import Thread


@contextmanager
def audio_server(shared: Path, account: str = "pubgplay") -> Iterator[Path]:
    """Create a dedicated virtual sound card for one player.

    Args:
        shared: Seat-specific temporary directory traversable by its ordinary user.
        account: Unprivileged player account shared only with its private socket.

    Yields:
        The native audio socket, ready for the game and the trusted recorder.
    """
    user = pwd.getpwnam(account)
    runtime = shared / "audio"
    runtime.mkdir(mode=0o700)
    os.chown(runtime, user.pw_uid, user.pw_gid)
    socket = runtime / "native"
    config = shared / "pulse.pa"
    config.write_text(
        f"load-module module-native-protocol-unix socket={socket} auth-anonymous=1\n"
        "load-module module-null-sink sink_name=game rate=24000 channels=1\n"
        "set-default-sink game\nset-default-source game.monitor\n"
    )
    config.chmod(0o444)
    env = {
        "PATH": "/usr/sbin:/usr/bin:/bin",
        "HOME": str(runtime),
        "XDG_RUNTIME_DIR": str(runtime),
        "PULSE_RUNTIME_PATH": str(runtime),
        "PULSE_STATE_PATH": str(runtime),
        "LC_ALL": "C",
    }
    with subprocess.Popen(
        [
            "pulseaudio",
            "-n",
            "-F",
            str(config),
            "--daemonize=no",
            "--use-pid-file=no",
            "--disallow-exit=yes",
            "--disallow-module-loading=yes",
            "--exit-idle-time=-1",
            "--log-target=stderr",
        ],
        env=env,
        user=user.pw_uid,
        group=user.pw_gid,
        extra_groups=[],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        stdin=subprocess.DEVNULL,
    ) as proc:
        try:
            until = time.monotonic() + 8
            while time.monotonic() < until:
                if proc.poll() is not None:
                    raise RuntimeError(
                        "Private audio server exited before accepting the game"
                    )
                if socket.is_socket():
                    result = subprocess.run(
                        ["pactl", "--server", f"unix:{socket}", "info"],
                        capture_output=True,
                        timeout=2,
                        check=False,
                    )
                    if result.returncode == 0:
                        break
                time.sleep(0.08)
            else:
                raise RuntimeError("Private game sound card did not start")
            yield socket
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()


@contextmanager
def monitor(socket: Path, path: Path) -> Iterator[int]:
    """Record one private PulseAudio stream and timestamp its first actual PCM samples.

    Args:
        socket: Dedicated sound server belonging to the selected screen.
        path: Fresh verifier-only WAVE destination.

    Yields:
        Monotonic nanoseconds corresponding to the start of the captured PCM.

    Raises:
        RuntimeError: The server never produced samples or stopped during recording.
    """
    rate = 24000
    frame_bytes = 2
    command = [
        "/usr/bin/parec",
        "--server",
        f"unix:{socket}",
        "--device=game.monitor",
        "--raw",
        "--format=s16le",
        "--channels=1",
        f"--rate={rate}",
        "--latency-msec=25",
        "--process-time-msec=10",
    ]
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with (
        os.fdopen(descriptor, "wb") as raw_file,
        wave.open(raw_file, "wb") as recording,
        subprocess.Popen(
            command,
            env={"PATH": "/usr/bin:/bin"},
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        ) as proc,
    ):
        recording.setparams((1, frame_bytes, rate, 0, "NONE", "not compressed"))
        assert proc.stdout is not None
        reader = None
        errors = []
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(proc.stdout, selectors.EVENT_READ)
                if not selector.select(7):
                    raise RuntimeError(
                        "The sound monitor attached but produced no samples"
                    )
                first = os.read(proc.stdout.fileno(), 4800)
            if not first or len(first) % frame_bytes:
                raise RuntimeError(
                    "The sound monitor did not return complete PCM frames"
                )
            initial_ns = time.monotonic_ns() - round(
                len(first) * 1e9 / (rate * frame_bytes)
            )
            recording.writeframesraw(first)

            def drain() -> None:
                """Copy the live PCM stream until the recorder closes its pipe."""
                try:
                    while chunk := proc.stdout.read(4800):
                        if len(chunk) % frame_bytes:
                            raise ValueError(
                                "Incomplete PCM frame at the end of the stream"
                            )
                        recording.writeframesraw(chunk)
                except (OSError, ValueError, wave.Error) as error:
                    errors.append(error)

            reader = Thread(target=drain, name="game-audio-capture", daemon=True)
            reader.start()
            yield initial_ns
            if proc.poll() is not None:
                raise RuntimeError("The private sound monitor stopped during capture")
        finally:
            if proc.poll() is None:
                proc.send_signal(signal.SIGINT)
                try:
                    proc.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
            if reader is not None:
                reader.join(timeout=4)
                if reader.is_alive() or errors:
                    raise RuntimeError(
                        "Could not finish writing the native audio recording"
                    ) from (errors[0] if errors else None)
