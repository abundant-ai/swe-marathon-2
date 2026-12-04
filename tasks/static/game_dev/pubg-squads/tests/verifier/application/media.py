"""Capture independent X11 frames and audio for qualitative game checks."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import subprocess
import time
import wave
from array import array
from dataclasses import asdict, dataclass
from pathlib import Path


@dataclass(frozen=True)
class Capture:
    """One labelled image obtained by the verifier from a native screen or a decoded recording."""

    actor: str
    elapsed_ms: int
    image: bytes


@dataclass(frozen=True)
class Display:
    """One verifier-owned desktop and its private X authority file."""

    actor: str
    number: int
    authority: Path
    width: int
    height: int


@dataclass(frozen=True)
class FrameRecord:
    """Host clock, frame size and content digest independent of game output files."""

    actor: str
    elapsed_ns: int
    width: int
    height: int
    sha256: str
    relative_path: str


def record_frame(
    display: Display, directory: Path, start_ns: int, label: str
) -> FrameRecord:
    """Read pixels from the named desktop and write an immutable evidence pair.

    Args:
        display: Trusted X11 desktop allocated by the supervisor to one launched client.
        directory: Private directory for verifier captures, outside any submitted filesystem.
        start_ns: Supervisor's monotonic timestamp for this playtest start.
        label: Supervisor-owned capture name used exactly once.

    Returns:
        A frame record referencing the actual captured bytes.

    Raises:
        RuntimeError: The display grab failed or yielded no requested image.
        FileExistsError: A capture identity has already been used.
    """
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", label) or display.number < 0:
        raise ValueError("Invalid trusted capture identity")
    filename = label + ".png"
    before = time.monotonic_ns()
    result = subprocess.run(
        [
            "/usr/bin/ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-nostdin",
            "-f",
            "x11grab",
            "-draw_mouse",
            "0",
            "-video_size",
            f"{display.width}x{display.height}",
            "-i",
            f":{display.number}.0",
            "-frames:v",
            "1",
            "-threads",
            "1",
            "-c:v",
            "png",
            "-f",
            "image2pipe",
            "pipe:1",
        ],
        env={"PATH": "/usr/bin:/bin", "XAUTHORITY": str(display.authority)},
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=15,
        check=False,
    )
    after = time.monotonic_ns()
    data = result.stdout
    if (
        result.returncode
        or len(data) < 32
        or data[:16] != b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR"
        or int.from_bytes(data[16:20], "big") != display.width
        or int.from_bytes(data[20:24], "big") != display.height
    ):
        raise RuntimeError("Trusted desktop capture failed for " + display.actor)
    record = FrameRecord(
        display.actor,
        (before + after) // 2 - start_ns,
        display.width,
        display.height,
        hashlib.sha256(data).hexdigest(),
        filename,
    )
    with (directory / filename).open("xb") as out:
        out.write(data)
    with (directory / (label + ".json")).open("x") as out:
        json.dump(asdict(record), out)
    return record


def audio_windows(capture: Path, milliseconds: int = 25) -> tuple[float, ...]:
    """Measure the RMS amplitude of consecutive host-captured PCM audio windows.

    Args:
        capture: Verifier-owned, signed-16 little-endian mono/stereo WAVE recording.
        milliseconds: Duration of each non-overlapping comparison window.

    Returns:
        Normalized root-mean-square amplitudes in [0,1], in time order. These can
        establish audible onsets but do not identify the specific game sound.

    Raises:
        ValueError: Unsupported or empty capture or an invalid analysis window.
    """
    if milliseconds <= 0 or milliseconds > 1000:
        raise ValueError("Invalid audio window")
    with wave.open(os.fspath(capture), "rb") as audio:
        if (
            audio.getsampwidth() != 2
            or audio.getcomptype() != "NONE"
            or audio.getnchannels() not in (1, 2)
        ):
            raise ValueError("Expected uncompressed signed 16-bit PCM")
        frames = max(1, round(audio.getframerate() * milliseconds / 1000))
        windows = []
        while sample := audio.readframes(frames):
            values = array("h")
            values.frombytes(sample)
            if os.sys.byteorder != "little":
                values.byteswap()
            windows.append(math.sqrt(sum(v * v for v in values) / len(values)) / 32768)
    if not windows:
        raise ValueError("Empty audio capture")
    return tuple(windows)
