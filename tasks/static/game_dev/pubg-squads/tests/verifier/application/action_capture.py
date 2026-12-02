"""Capture a short action from synchronized, independently attributed audio and display streams."""

from __future__ import annotations

import hashlib
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import asdict
from pathlib import Path

from verifier.application.desktop import input_event
from verifier.application.media import audio_windows, record_frame
from verifier.application.observer import measurement
from verifier.application.room import Client
from verifier.application.sound import monitor


def record_action(
    client: Client,
    observers: list[tuple[int, Client]],
    args: tuple[str, ...],
    root: Path,
    origin: int,
    seq: int,
    audio: bool,
    *,
    hold_ms: int = 0,
    held_view: bool = False,
) -> dict:
    """Capture a real frame sequence during the event, including a nearby client.

    Args:
        client: Native launch to receive the ordinary input.
        observers: Distinct real desks recording its effect.
        args: Bounded xdotool arguments validated by the upstream worker.
        root: Private capture directory.
        origin: Supervisor monotonic origin.
        seq: Unique controller operation number.
        audio: Whether to record both native sound monitor streams as well.
        hold_ms: Actual validated key or mouse hold in milliseconds.
        held_view: Photograph a settled moment during the hold for a fixed camera comparison.

    Returns:
        Frame/audio references, delivered control and the actual host timestamp.
    """
    captures = []
    files = {}
    beginnings = {}
    with (
        ThreadPoolExecutor(max_workers=len(observers) + 1) as workers,
        ExitStack() as sounds,
    ):
        if audio:
            for slot, observer in observers:
                wav = root / f"action{seq}-seat{slot}.wav"
                beginnings[slot] = sounds.enter_context(
                    monitor(observer.audio_socket, wav)
                )
                files[slot] = wav

        def batch(index: int) -> list[dict]:
            """Read the two screens concurrently, storing separately attributable captures.

            Args:
                index: Ordered frame index in this input sequence.

            Returns:
                Independent host records and true per-frame timestamps.
            """
            jobs = [
                (
                    slot,
                    observer,
                    workers.submit(
                        record_frame,
                        observer.display,
                        root,
                        origin,
                        f"a{seq}-s{slot}-f{index}",
                    ),
                )
                for slot, observer in observers
            ]
            return [
                {
                    **asdict(job.result()),
                    "slot": slot,
                    "sequence": seq,
                    "engine": measurement(observer.probe_dir),
                }
                for slot, observer, job in jobs
            ]

        captures.extend(batch(0))
        at = time.monotonic_ns()
        sent = workers.submit(input_event, client.display, args)
        times = {0.04, 0.16, 0.36, 0.74}
        if held_view:
            times = {0.6 * hold_ms / 1000}
        elif hold_ms >= 400:
            midpoint, release = hold_ms / 2000, hold_ms / 1000
            times.update(
                (
                    midpoint,
                    midpoint + 0.25,
                    midpoint + 0.55,
                    midpoint + 0.95,
                    release + 0.12,
                    release + 0.40,
                )
            )
        for index, when in enumerate(sorted(times), 1):
            time.sleep(max(0.0, when - (time.monotonic_ns() - at) / 1e9))
            captures.extend(batch(index))
        sent.result(timeout=10)
    clips = []
    for slot, path in files.items():
        rms = audio_windows(path)
        with path.open("rb") as file:
            digest = hashlib.file_digest(file, "sha256").hexdigest()
        clips.append(
            {
                "slot": slot,
                "path": path.name,
                "sha256": digest,
                "window_ms": 25,
                "input_after_start_ms": (at - beginnings[slot]) / 1e6,
                "rms": [round(v, 5) for v in rms],
            }
        )
    return {
        "frames": captures,
        "audio": clips,
        "input": list(args),
        "delivered": True,
        "input_ns": at - origin,
    }
