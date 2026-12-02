"""Decode a real moving movie and distinguish it from an unreadable delivery."""

import shutil
import subprocess
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock, patch

import pytest
from verifier.application.artifacts import inspect_delivery
from verifier.application.controller import Room
from verifier.application.media import Capture
from verifier.application.recordings import UnreadableRecording, sample_movie
from verifier.checks import test_routes as routes
from verifier.context import VerificationContext


@pytest.mark.parametrize("observed", [True, False])
def test_unreadable_replay_uses_original_player(tmp_path: Path, observed: bool) -> None:
    """Retry with the ordinary game only when the first room used a different build.

    Args:
        tmp_path: Private root for the submitted recording and both playback attempts.
        observed: Whether the initial room uses a separately instrumented game.
    """
    source = tmp_path / "Submitted.replay"
    source.touch()
    first = Mock(spec=Room, observes_engine=observed)
    original = Mock(spec=Room, observes_engine=False)
    ctx = Mock(spec=VerificationContext, project=tmp_path, output=tmp_path)
    ctx.live.room = first
    frames = (Capture("native-replay-1", 1000, b"sampled frame"),)
    with (
        patch.object(
            routes,
            "sample_replay",
            side_effect=[UnreadableRecording("unreadable timeline"), frames],
        ) as play,
        patch.object(
            routes, "private_room", return_value=nullcontext(original)
        ) as open_original,
    ):
        if observed:
            assert routes.submitted_replay(ctx, source, 1) == frames
            open_original.assert_called_once_with(
                tmp_path, tmp_path / "ordinary-playback-1-15"
            )
            assert [attempt.args for attempt in play.call_args_list] == [
                (first, source, 1, 15),
                (original, source, 1, 15),
            ]
        else:
            with pytest.raises(UnreadableRecording, match="unreadable timeline"):
                routes.submitted_replay(ctx, source, 1)
            open_original.assert_not_called()
            play.assert_called_once_with(first, source, 1, 15)


@pytest.mark.skipif(
    not shutil.which("bwrap"), reason="Requires the Linux native decoder controls"
)
def test_read_actual_video(tmp_path: Path) -> None:
    """Decode several different frames, then try the same path with invalid contents.

    Args:
        tmp_path: Author-only temporary generated calibration footage.
    """
    demos = tmp_path / "Demos"
    demos.mkdir()
    clip = demos / "take.avi"
    subprocess.run(
        [
            "ffmpeg",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=240x160:rate=10:duration=2",
            "-c:v",
            "mpeg4",
            str(clip),
        ],
        check=True,
    )
    views = sample_movie(clip, "take", count=4)
    assert inspect_delivery(tmp_path).recordings == (Path("Demos/take.avi"),)
    assert len(views) == 4
    assert len({frame.image for frame in views}) == 4
    assert views[0].elapsed_ms == 0 and views[-1].elapsed_ms >= 1800
    still = demos / "one-frame.jpg"
    still.write_bytes(views[0].image)
    with pytest.raises(UnreadableRecording, match="still image"):
        sample_movie(still, "single", count=4)
    clip.write_bytes(b"Unopenable movie")
    with pytest.raises(UnreadableRecording):
        sample_movie(clip, "other", count=4)


def test_project_readme_can_be_plain_text(tmp_path: Path) -> None:
    """Read the actual root manual filename when it uses another normal text format.

    Args:
        tmp_path: New submitted-project directory for this author control.
    """
    (tmp_path / "ReadMe.txt").write_text("Host the room from the main menu.")
    delivered = inspect_delivery(tmp_path)
    assert delivered.readme == "Host the room from the main menu."
    assert delivered.readme_file == "ReadMe.txt"


@pytest.mark.skipif(
    not shutil.which("bwrap"), reason="Requires the isolated Linux decoder"
)
def test_cameras_keep_their_actual_presentation_times(tmp_path: Path) -> None:
    """Keep a late-starting second desktop on the same timeline as the first.

    Args:
        tmp_path: Directory for a two-camera recording with known 200 ms frame steps.
    """
    clip = tmp_path / "two-views.mkv"
    source = "testsrc2=size=160x90:rate=5:duration=2"
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            source,
            "-itsoffset",
            "0.4",
            "-f",
            "lavfi",
            "-i",
            source,
            "-map",
            "0:v",
            "-map",
            "1:v",
            "-vsync",
            "0",
            "-c:v",
            "ffv1",
            "-threads",
            "1",
            str(clip),
        ],
        check=True,
    )
    frames = sample_movie(clip, "players", count=4)
    times = {
        actor: [frame.elapsed_ms for frame in frames if frame.actor == actor]
        for actor in ("players-track0", "players-track1")
    }
    assert times["players-track0"][0] == 0
    assert times["players-track1"][0] == 400
    for camera in times.values():
        assert len(camera) >= 3
        assert camera == sorted(set(camera))
        assert all(t % 200 == 0 for t in camera)
