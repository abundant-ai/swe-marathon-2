"""Compare independently calibrated shader-only map observations with labelled game histories."""

import os
from dataclasses import replace
from pathlib import Path

import pytest

pytest.importorskip("pydantic_ai")
from verifier.application.circles import PixelCircle
from verifier.application.map_measurement import MapMeasurement
from verifier.application.screen_zone import CapturedMap, calibrated_frames
from verifier.application.zone_watch import CHECKPOINTS
from verifier.checks.test_zone import (
    CLOSURE,
    PHASES,
    RADII,
    check_motion,
    check_schedule,
    expected_radius,
    phase_index,
)


@pytest.mark.parametrize("use_ruler", (True, False))
def test_shader_map_uses_independent_scale_and_white_destination(
    use_ruler: bool,
) -> None:
    """Measure the full path under rotation and disprove a destination on the opposite side.

    Args:
        use_ruler: Whether both maps show a measurable bar for their displayed distances.
    """
    anchors = {"farm": 120 + 110j, "depot": 290 + 130j, "ridge": 240 + 260j}
    centres = [0j, 20 + 15j, 30 + 20j, 35 + 23j, 37 + 26j, 39 + 27j]
    pairs = []
    for index, when in enumerate(t for t in CHECKPOINTS if t != CHECKPOINTS[-2]):
        phase = phase_index(when)
        _, move, end = PHASES[phase]
        fraction = min(1, max(0, (when - move) / (end - move)))
        at = centres[phase] + fraction * (centres[phase + 1] - centres[phase])
        both = []
        for seat, (factor, offset) in enumerate(
            ((0.7 + 0j, 435 + 330j), (0.9j, 560 + 280j))
        ):

            def circle(
                point: complex,
                radius: float,
                zoom: complex = factor,
                origin: complex = offset,
            ) -> PixelCircle:
                """Project a known fixture circle into one synthetic client's screen."""
                mapped = point * zoom + origin
                return PixelCircle(mapped.real, mapped.imag, radius * abs(zoom))

            pawn = complex(12 + index * 13 + seat * 30, 2 * index)
            view = MapMeasurement(
                circle(at, expected_radius(when)) if when < CLOSURE else None,
                circle(centres[phase + 1], RADII[phase + 1]),
                {name: p * factor + offset for name, p in anchors.items()},
                1 / abs(factor) if use_ruler else None,
                100 * abs(factor) if use_ruler else None,
                pawn * factor + offset,
            )
            both.append(CapturedMap(when, view))
        pairs.append(tuple(both))
    if not use_ruler:
        with pytest.raises(RuntimeError, match="visible rulers"):
            calibrated_frames(pairs)
        return
    frames, tolerance, agree = calibrated_frames(pairs)
    assert (
        agree and check_schedule(frames, tolerance) and check_motion(frames, tolerance)
    )
    left, right = pairs[0]
    bad = replace(right.view.white, x=right.view.white.x - 50)
    tampered = [(left, replace(right, view=replace(right.view, white=bad))), *pairs[1:]]
    assert not calibrated_frames(tampered)[2]
    one_ruler = [
        (left, replace(right, view=replace(right.view, metres_per_pixel=None)))
        for left, right in pairs
    ]
    with pytest.raises(RuntimeError, match="visible rulers"):
        calibrated_frames(one_ruler)
    static_maps = []
    for pair in pairs:
        static_maps.append(
            tuple(
                replace(
                    current,
                    view=replace(current.view, blue=opening.view.blue, own_marker=None),
                )
                for current, opening in zip(pair, pairs[0], strict=True)
            )
        )
    visually_frozen, measured_tolerance, _ = calibrated_frames(static_maps)
    assert not check_schedule(visually_frozen, measured_tolerance)
    mislabelled = [
        (
            left,
            replace(
                right,
                view=replace(
                    right.view, metres_per_pixel=1.4 * right.view.metres_per_pixel
                ),
            ),
        )
        for left, right in pairs
    ]
    with pytest.raises(RuntimeError, match="scales disagree"):
        calibrated_frames(mislabelled)
    wrong_units = [
        tuple(
            replace(
                seat,
                view=replace(
                    seat.view, metres_per_pixel=1.4 * seat.view.metres_per_pixel
                ),
            )
            for seat in pair
        )
        for pair in pairs
    ]
    wrong_frames, margin, _ = calibrated_frames(wrong_units)
    assert not check_schedule(wrong_frames, margin)


@pytest.mark.skipif(
    os.environ.get("SQUAD_NATIVE_CONTROL") != "1",
    reason="Requires two independent native Linux desktops",
)
def test_two_map_captures_restore_players_to_world(tmp_path: Path) -> None:
    """Use the real M binding on both windows, then verify each original world returned.

    Args:
        tmp_path: Private author-side capture directory.
    """
    import subprocess
    import time
    from contextlib import ExitStack

    from PIL import Image
    from verifier.application.desktop import desktop
    from verifier.application.media import record_frame
    from verifier.application.room import Client
    from verifier.application.zone_watch import map_pair

    tcl = tmp_path / "arena.tcl"
    tcl.write_text(
        "wm geometry . 480x240+0+0\nwm overrideredirect . 1\n"
        "set open 0\n. configure -background #204020\n"
        'bind . <KeyPress-m> {set open 1; . configure -background "#4070b0"}\nbind . <KeyPress-Escape> {set open 0; . configure -background "#204020"}\n'
        "update\nfocus -force .\n"
        "set ready [open [lindex $argv 0] w]; close $ready\n"
    )
    start = time.monotonic_ns()
    clients = []
    with ExitStack() as stack:
        for seat in range(2):
            name = f"map-seat{seat}"
            view = stack.enter_context(desktop(name, 201 + seat, 480, 240, tmp_path))
            ready = tmp_path / f"ready-{seat}"
            proc = subprocess.Popen(
                ["wish", str(tcl), str(ready)],
                env={
                    **os.environ,
                    "DISPLAY": f":{view.number}",
                    "XAUTHORITY": str(view.authority),
                },
            )
            stack.callback(proc.wait, 5)
            stack.callback(proc.terminate)
            until = time.monotonic() + 6
            while not ready.exists() and time.monotonic() < until:
                time.sleep(0.05)
            assert ready.exists()
            clients.append(
                Client(
                    name,
                    name,
                    view,
                    proc,
                    tmp_path / "unused-audio",
                    tmp_path / name,
                )
            )
        shots = map_pair(tmp_path, tuple(clients), start, 16)
        assert abs(shots[0]["elapsed_ns"] - shots[1]["elapsed_ns"]) < 700_000_000
        for index, shot in enumerate(shots):
            after = record_frame(
                clients[index].display, tmp_path, start, f"restored-{index}"
            )
            for filename, colour in (
                (shot["world"]["relative_path"], (32, 64, 32)),
                (shot["relative_path"], (64, 112, 176)),
                (after.relative_path, (32, 64, 32)),
            ):
                with Image.open(tmp_path / filename) as image:
                    assert image.convert("RGB").getpixel((100, 120)) == colour


def test_loading_screen_does_not_start_the_zone_clock(tmp_path: Path) -> None:
    """Use real OCR to distinguish two players opening maps from one player still loading.

    Args:
        tmp_path: Private capture directory with the player HUD, opening map and loading screen.
    """
    import hashlib
    import shutil

    from PIL import Image, ImageDraw, ImageFont
    from verifier.application.zone_watch import opened_playable_maps

    if not shutil.which("tesseract"):
        pytest.skip("The native HUD reader requires tesseract")
    font = ImageFont.truetype("DejaVuSans.ttf", 32)

    def frame(name: str, labels: tuple[tuple[int, int, str], ...]) -> dict[str, str]:
        """Draw and hash one controlled display whose contents are fixed by the caller.

        Args:
            name: Output filename inside the temporary capture directory.
            labels: Visible texts with their exact pixel locations.

        Returns:
            The captured relative path and its file digest.
        """
        image = Image.new("RGB", (640, 360), "#28343a")
        draw = ImageDraw.Draw(image)
        for x, y, label in labels:
            draw.text((x, y), label, fill="white", font=font)
        path = tmp_path / name
        image.save(path)
        return {
            "relative_path": name,
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        }

    world = frame("world.png", ((24, 15, "West player"),))
    loading = frame("loading.png", ((24, 15, "Loading"),))
    atlas = frame(
        "map.png", ((30, 25, "Farm"), (375, 123, "Depot"), (160, 260, "Ridge"))
    )
    active = {**atlas, "world": world}
    assert opened_playable_maps(tmp_path, [active, active])
    assert not opened_playable_maps(tmp_path, [active, {**atlas, "world": loading}])
    assert not opened_playable_maps(tmp_path, [active, {**atlas, "world": atlas}])
