"""Exercise verifier capture against two independent, interactive native desktops."""

import os
import re
import shutil
import subprocess
import time
import wave
from array import array
from contextlib import ExitStack
from pathlib import Path

import pytest
from verifier.application.desktop import click_text, desktop, visible_text
from verifier.application.media import audio_windows, record_frame


@pytest.mark.skipif(
    any(
        not shutil.which(command)
        for command in ("Xvfb", "wish", "ffmpeg", "tesseract", "xdotool")
    ),
    reason="Requires the author-side native display image",
)
def test_native_screens_and_inputs(tmp_path: Path) -> None:
    """Read, click and re-read real windows while checking input isolation.

    Args:
        tmp_path: Private capture and display-authority directory.
    """
    scene = tmp_path / "room.tcl"
    scene.write_text(
        "wm geometry . 480x240+0+0\n"
        "wm overrideredirect . 1\n"
        "button .room -text {Join Room} -font {{DejaVu Sans} 26} "
        "-command {.room configure -text {Room Joined}}\n"
        "pack .room -expand 1 -fill both\n"
    )
    started = time.monotonic_ns()
    with ExitStack() as stack:
        views = [
            stack.enter_context(desktop(f"seat{n}", 190 + n, 480, 240, tmp_path))
            for n in range(2)
        ]
        for view in views:
            process = subprocess.Popen(
                ["wish", str(scene)],
                stdin=subprocess.DEVNULL,
                env={
                    **os.environ,
                    "DISPLAY": f":{view.number}",
                    "XAUTHORITY": str(view.authority),
                },
            )
            stack.callback(process.wait, 5)
            stack.callback(process.terminate)
        for n, view in enumerate(views):
            deadline = time.monotonic() + 8
            attempt = 0
            while time.monotonic() < deadline:
                before = record_frame(view, tmp_path, started, f"before{n}-{attempt}")
                lines = visible_text(tmp_path / before.relative_path)
                if any("Join Room" in row.text for row in lines):
                    break
                attempt += 1
                time.sleep(0.08)
            else:
                pytest.fail("The native room never drew its Join Room button")
            if n == 0:
                assert click_text(view, lines, re.compile("Join Room", re.IGNORECASE))
        after = [
            record_frame(view, tmp_path, started, f"after{n}")
            for n, view in enumerate(views)
        ]
        for frame, expected in zip(after, ("Room Joined", "Join Room"), strict=True):
            assert any(
                expected in row.text
                for row in visible_text(tmp_path / frame.relative_path)
            )
        assert after[0].sha256 != after[1].sha256


def test_capture_audio_activity(tmp_path: Path) -> None:
    """Distinguish silence and audible samples at known positions in a PCM stream.

    Args:
        tmp_path: Writable directory for the synthetic control recording.
    """
    recording = tmp_path / "audio.wav"
    with wave.open(str(recording), "wb") as stream:
        stream.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        samples = array("h", [0] * 200 + [8192, -8192] * 100 + [0] * 200)
        stream.writeframes(samples.tobytes())
    assert audio_windows(recording) == (0, 0.25, 0)


@pytest.mark.skipif(
    not shutil.which("pulseaudio"), reason="Requires the native audio control image"
)
def test_live_game_audio_isolated_by_seat(tmp_path: Path) -> None:
    """Play a test tone into one native output during two simultaneous recordings.

    Args:
        tmp_path: Private destination for separately captured WAV files.
    """
    import math
    import tempfile

    from verifier.application.sound import audio_server, monitor

    with ExitStack() as stack:
        shared = [
            Path(stack.enter_context(tempfile.TemporaryDirectory(dir="/var/tmp")))
            for _ in range(2)
        ]
        for path in shared:
            path.chmod(0o711)
        sockets = [stack.enter_context(audio_server(path)) for path in shared]
        tone = tmp_path / "tone.wav"
        with wave.open(str(tone), "wb") as out:
            out.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
            data = array(
                "h",
                (
                    int(16000 * math.sin(i * math.tau * 440 / 24000))
                    for i in range(24000)
                ),
            )
            out.writeframes(data.tobytes())
        clips = [tmp_path / f"seat{n}.wav" for n in range(2)]
        with ExitStack() as recordings:
            origins = []
            for socket, clip in zip(sockets, clips, strict=True):
                origins.append(recordings.enter_context(monitor(socket, clip)))
            issued = time.monotonic_ns()
            subprocess.run(
                [
                    "paplay",
                    "--server",
                    f"unix:{sockets[0]}",
                    "--latency-msec=50",
                    str(tone),
                ],
                timeout=12,
                check=True,
            )
            time.sleep(0.3)
        active = audio_windows(clips[0])
        assert max(active) > 0.1
        first_tone = next(
            index * 0.025 for index, rms in enumerate(active) if rms > 0.1
        )
        assert abs(first_tone - (issued - origins[0]) / 1e9) < 0.3
        assert max(audio_windows(clips[1])) < 0.001
