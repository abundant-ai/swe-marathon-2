"""Inspect supplied playthrough media separately from live, independently reproduced matches."""

from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from verifier.application.media import Capture


class UnreadableRecording(ValueError):
    """The native decoder opened the supplied file but could not recover a video track."""


def decoder_prefix(
    clip: Path, frames: Path | None = None, cpu_seconds: int = 25
) -> list[str]:
    """Expose only one immutable input to an unprivileged offline media decoder.

    Args:
        clip: Verifier-created read-only copy of a single source recording.
        frames: Optional empty output directory for one decoded stream.
        cpu_seconds: CPU budget for this invocation of the decoder.

    Returns:
        Argument vector before ffprobe or ffmpeg, independent of submitted path strings.
    """
    args = [
        "runuser",
        "-u",
        "nobody",
        "--",
        "bwrap",
        "--unshare-all",
        "--new-session",
        "--die-with-parent",
        "--clearenv",
        "--ro-bind",
        "/usr",
        "/usr",
        "--dev",
        "/dev",
        "--tmpfs",
        "/tmp",
        "--ro-bind",
        str(clip),
        "/clip",
        "--setenv",
        "PATH",
        "/usr/bin:/bin",
    ]
    if frames is not None:
        args.extend(("--bind", str(frames), "/frames"))
    args.extend(("--dir", "/etc"))
    for path in ("/etc/alternatives", "/etc/ld.so.cache"):
        if os.path.exists(path):
            args.extend(("--ro-bind", path, path))
    for path in ("/bin", "/lib", "/lib64"):
        if os.path.islink(path):
            args.extend(("--symlink", os.readlink(path), path))
        elif os.path.exists(path):
            args.extend(("--ro-bind", path, path))
    return [
        *args,
        "--",
        "/usr/bin/prlimit",
        f"--cpu={cpu_seconds}",
        "--as=4294967296",
        "--fsize=4194304",
        "--nofile=80",
        "--",
    ]


def decoded_output(prefix: list[str], args: list[str], *, timeout: int = 30) -> bytes:
    """Run a resource-bounded decoder and read its small output only after exit.

    Args:
        prefix: Verifier-owned sandbox and resource limits.
        args: Hardcoded tool plus literal metadata or video sampling options.
        timeout: Maximum wall time for this metadata read or sequential decode.

    Returns:
        Up to four MiB of decoded picture or technical metadata.

    Raises:
        UnreadableRecording: The tool reported invalid submitted media.
        RuntimeError: The decoder timed out or could not run reliably.
    """
    with tempfile.TemporaryFile() as output:
        try:
            run = subprocess.run(
                [*prefix, *args],
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=subprocess.DEVNULL,
                check=False,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("The recording decoder timed out") from exc
        if run.returncode in (-9, -24, 137, 152):
            raise RuntimeError("The recording decoder exhausted its resource allowance")
        if run.returncode != 0:
            raise UnreadableRecording("The decoder could not read the submitted video")
        output.seek(0)
        data = output.read(4_194_305)
    if len(data) > 4_194_304:
        raise RuntimeError(
            "The resulting diagnostic or frame exceeds its bounded output"
        )
    return data


def sample_track(
    clip: Path, label: str, track: int, times: set[float]
) -> list[Capture]:
    """Decode one camera once and preserve the presentation timestamp of every selected frame.

    Args:
        clip: Immutable recording in the verifier's temporary directory.
        label: Recording identifier provided by the verifier.
        track: Video stream index supplied by ffprobe.
        times: Requested sample times in seconds on the shared recording timeline.

    Returns:
        Selected JPEG frames labelled with their actual time in the container.
    """
    frames = clip.parent / f"track-{track}"
    frames.mkdir(mode=0o700)
    shutil.chown(frames, user="nobody")
    # A camera can have its own keyframe cadence. Select during a linear decode so
    # the two cameras present the same instant even when a seek index is inaccurate.
    ordered = sorted(times)
    terms = [f"gt({t:.6f},prev_selected_t)*gte(t,{t:.6f})" for t in ordered[1:]]
    expression = "+".join([f"isnan(prev_selected_t)*gte(t,{ordered[0]:.6f})", *terms])
    count = len(times)
    prefix = decoder_prefix(clip, frames, cpu_seconds=25 * count)
    decoded_output(
        prefix,
        [
            "/usr/bin/ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-protocol_whitelist",
            "file",
            "-threads",
            "1",
            "-copyts",
            "-start_at_zero",
            "-i",
            "/clip",
            "-map",
            f"0:{track}",
            "-frames:v",
            str(count),
            "-vf",
            f"select='{expression}',scale='min(1280,iw)':-2",
            "-vsync",
            "0",
            "-enc_time_base",
            "1:1000",
            "-threads",
            "1",
            "-c:v",
            "mjpeg",
            "-q:v",
            "3",
            "-frame_pts",
            "1",
            "-f",
            "image2",
            "/frames/%014d.jpg",
        ],
        timeout=30 * count,
    )
    files = sorted(frames.glob("*.jpg"))
    if len(files) > count:
        raise RuntimeError("The recording decoder produced more frames than requested")
    captures = []
    for file in files:
        if file.is_symlink() or not file.is_file() or file.stat().st_size > 4_194_304:
            raise RuntimeError("The recording decoder produced an invalid frame")
        jpeg = file.read_bytes()
        if not jpeg.startswith(b"\xff\xd8"):
            raise UnreadableRecording("The recording did not decode to a JPEG frame")
        captures.append(Capture(f"{label}-track{track}", int(file.stem), jpeg))
    return captures


def sample_movie(source: Path, label: str, count: int = 12) -> tuple[Capture, ...]:
    """Read chronological frames and actual presentation times from all video tracks.

    Args:
        source: Recording in the already containment-checked and quiescent transfer.
        label: Supervisor-assigned recording identifier.
        count: Number of uniformly distributed samples per video stream.

    Returns:
        Each track's decoded frames, identified independently of its filename.
    """
    if count < 2:
        raise ValueError("At least two sampling times are required")
    with tempfile.TemporaryDirectory(prefix="squad-movie-", dir="/var/tmp") as tmp:
        folder = Path(tmp)
        folder.chmod(0o711)
        clip = folder / "input"
        shutil.copyfile(source, clip)
        clip.chmod(0o444)
        prefix = decoder_prefix(clip)
        try:
            decoded_output(prefix, ["/usr/bin/ffprobe", "-version"])
        except UnreadableRecording as exc:
            raise RuntimeError(
                "The isolated video decoder failed its startup control"
            ) from exc
        data = decoded_output(
            prefix,
            [
                "/usr/bin/ffprobe",
                "-v",
                "error",
                "-protocol_whitelist",
                "file",
                "-select_streams",
                "v",
                "-show_chapters",
                "-show_entries",
                "stream=index,duration,start_time:stream_tags=DURATION:format=duration,format_name:chapter=start_time",
                "-of",
                "json",
                "/clip",
            ],
        )
        metadata = json.loads(data)
        if not metadata.get("streams"):
            raise UnreadableRecording("No video stream in the submitted recording")
        images = []
        for track in metadata["streams"]:
            try:
                tag = track.get("tags", {}).get("DURATION", "")
                hours = tag.split(":")
                tag_duration = (
                    (float(hours[0]) * 3600 + float(hours[1]) * 60 + float(hours[2]))
                    if len(hours) == 3
                    else 0.0
                )
                duration = float(
                    track.get("duration")
                    or tag_duration
                    or metadata.get("format", {}).get("duration", 0)
                )
            except (TypeError, ValueError) as exc:
                raise RuntimeError(
                    "This recording needs an alternate method to establish its duration"
                ) from exc
            if not math.isfinite(duration) or duration <= 0:
                container = metadata.get("format", {}).get("format_name", "")
                if container.endswith("_pipe") or container in {"image2", "image2pipe"}:
                    raise UnreadableRecording("This delivered file is a still image")
                raise RuntimeError(
                    "No usable presentation timeline for the submitted recording"
                )
            last = duration - min(0.15, duration / 10)
            times = {last * i / (count - 1) for i in range(count)}
            # Chapter titles are never evidence. Use chapter times as additional places
            # to inspect the actual stream before, during and after a documented action.
            chapters = metadata.get("chapters", [])
            for chapter in chapters[:60]:
                try:
                    at = float(chapter["start_time"])
                except (KeyError, TypeError, ValueError):
                    continue
                if math.isfinite(at) and 0 <= at <= duration:
                    times.update(
                        min(last, max(0, at + offset)) for offset in (-0.8, 0.15, 1.1)
                    )
            images.extend(sample_track(clip, label, int(track["index"]), times))
        if len(images) < 2:
            raise UnreadableRecording(
                "Could not recover a sequence of pictures from this recording"
            )
        return tuple(images)
