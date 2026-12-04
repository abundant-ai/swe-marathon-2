"""Run the reference recorder on genuine Linux desktop windows with visible state changes."""

import json
import os
import selectors
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[1] / "solution/project/Tools"


@pytest.mark.skipif(
    not shutil.which("Xvfb") or not shutil.which("wish"),
    reason="Requires a native X display",
)
@pytest.mark.parametrize("version", [11, 15, 16])
def test_original_oddish_controls_click_coordinates(
    tmp_path: Path, version: int
) -> None:
    """Read and click native controls on actual hosted game frames.

    Args:
        tmp_path: Private X display, test window and input log for this calibration.
        version: Hosted release that produced the original screenshot.
    """
    from verifier.application.desktop import desktop, visible_text

    sys.path.insert(0, str(TOOLS))
    try:
        from demo_desktop import (
            HOST_BUTTON,
            JOIN_BUTTON,
            READY_BUTTON,
            ROOM_TITLE,
            SQUAD_BUTTONS,
            Player,
        )
    finally:
        sys.path.remove(str(TOOLS))
    screen = "squad-room" if version == 16 else "main-menu"
    frame = Path(__file__).parent / f"fixtures/oddish-v{version}-{screen}.png"
    window = tmp_path / "show.tcl"
    window.write_text(
        "wm overrideredirect . 1\nwm geometry . 1280x720+0+0\n"
        "image create photo photo -file [lindex $argv 0]\n"
        "canvas .screen -bd 0 -highlightthickness 0 -width 1280 -height 720\n"
        ".screen create image 0 0 -anchor nw -image photo\npack .screen\n"
        'bind .screen <Button-1> {puts "%x %y"; flush stdout}\n'
    )
    extracted = {line.text: line for line in visible_text(frame, enlarge=True)}
    if version == 16:
        controls = [
            ("SQUAD ROOM", ROOM_TITLE, (51, 31, 260, 67)),
            ("Squad 01", SQUAD_BUTTONS, (50, 153, 270, 188)),
            ("Squad 02", SQUAD_BUTTONS, (290, 153, 510, 188)),
            ("Ready", READY_BUTTON, (54, 555, 259, 604)),
        ]
    else:
        assert "127.0.0.1:7777" in extracted
        controls = [
            ("Host a room", HOST_BUTTON, (450, 421, 625, 469)),
            ("Join room", JOIN_BUTTON, (648, 421, 828, 469)),
        ]
    with desktop("menu-calibration", 209, 1280, 720, tmp_path) as display:
        env = {**os.environ, "DISPLAY": ":209", "XAUTHORITY": str(display.authority)}
        with subprocess.Popen(
            ["wish", str(window), str(frame)],
            env=env,
            stdout=subprocess.PIPE,
            text=True,
        ) as view:
            try:
                assert view.stdout is not None
                player = Player(0, ":209", env)
                with selectors.DefaultSelector() as buttons:
                    buttons.register(view.stdout, selectors.EVENT_READ)
                    for name, region, (left, top, right, bottom) in controls:
                        if version != 16:
                            label = extracted[name]
                            assert left <= (label.left + label.right) // 2 < right
                            assert top <= (label.top + label.bottom) // 2 < bottom
                        player.find(
                            "^" + name + "$", timeout=12, click=True, region=region
                        )
                        assert buttons.select(4), f"No mouse event for {name}"
                        x, y = map(int, view.stdout.readline().split())
                        assert left <= x < right and top <= y < bottom
            finally:
                view.terminate()


@pytest.mark.skipif(
    not TOOLS.is_dir() or not shutil.which("Xvfb"),
    reason="Requires the native author recorder and eight X displays",
)
def test_paired_tracks_and_chapter_marks(tmp_path: Path) -> None:
    """Read two real interactive windows and recover both distinct tracks and their chapter times.

    Args:
        tmp_path: Fresh private fixture directory for the Linux author controls.
    """
    sys.path.insert(0, str(TOOLS))
    try:
        from demo_desktop import native_players, record_pair
    finally:
        sys.path.remove(str(TOOLS))
    (tmp_path / "play.sh").write_text('exec wish "$PWD/interactive.tcl" "$@"\n')
    (tmp_path / "interactive.tcl").write_text(
        "wm geometry . 1280x720+0+0\nwm overrideredirect . 1\n"
        "set name [lsearch -inline -glob $argv {-PlayerName=*}]\nset name [string range $name 12 end]\n"
        "button .b -text $name -font {{DejaVu Sans} 36} -command {.b configure -text {Changed}}\n"
        "pack .b -fill both -expand 1\n"
    )
    movie = tmp_path / "two.mkv"
    with native_players(tmp_path, tmp_path / "windows") as seats:
        a, b = seats[0], seats[4]
        a.find("Ridge01")
        b.find("Ridge05")
        with record_pair(a, b, movie) as mark:
            time.sleep(0.8)
            a.find("Ridge01", click=True)
            a.find("Changed")
            b.find("Ridge05")
            mark("First view changed")
            time.sleep(0.75)
            b.find("Ridge05", click=True)
            b.find("Changed")
            mark("Both views changed")
            time.sleep(0.75)
    probe = json.loads(
        subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-of",
                "json",
                "-show_streams",
                "-show_chapters",
                str(movie),
            ]
        )
    )
    assert [s["tags"]["title"] for s in probe["streams"]] == ["Ridge01", "Ridge05"]
    assert [s["tags"]["title"] for s in probe["chapters"]] == [
        "First view changed",
        "Both views changed",
    ]
    assert (
        max(
            abs(float(s["start_time"]) - float(probe["streams"][0]["start_time"]))
            for s in probe["streams"]
        )
        < 0.3
    )
    retained = os.environ.get("SQUAD_NATIVE_EVIDENCE")
    if retained:
        shutil.copyfile(movie, Path(retained) / "two-native-windows.mkv")


def test_map_readout_from_hosted_round() -> None:
    """Resolve the compass glyph on the real eight-player Oddish round and reject incomplete lines."""
    sys.path.insert(0, str(TOOLS))
    try:
        from demo_desktop import grid_position
    finally:
        sys.path.remove(str(TOOLS))
    assert grid_position("Grid X195.5 Y0.0 HO") == (195.5, 0, 0)
    assert grid_position("Grid X 47.8 ¥Y1.0 HO") == (47.8, 1.0, 0)
    assert grid_position("Grid X−12,4 Y143.4 H I8O") == (-12.4, 143.4, 180)
    assert grid_position("Grid X197.6 Y-18 HO") == (197.6, -1.8, 0)
    assert grid_position("Grid X-1976 Y00 H180") == (-197.6, 0, 180)
    assert grid_position("Grid X197.6 Y-1 H0") is None
    assert grid_position("Grid X195.5 Y0.0 H") is None
    assert grid_position("Grid X195.5 Y0.0 H999") is None


def test_body_looter_repositions_after_missing_prompt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Exercise the recovery after the trial 187 player's first approach failed.

    Args:
        monkeypatch: Make the native recorder module importable from its runtime directory.
    """
    from unittest.mock import Mock, call

    monkeypatch.syspath_prepend(str(TOOLS))
    from capture_routes import open_body
    from demo_desktop import Player

    player = Mock(spec=Player)
    player.open_item.side_effect = [RuntimeError("No Search body prompt"), None]
    player.lines.return_value = []
    open_body(player, 196.0, 0.0, -1)
    assert player.walk_to.call_args_list == [
        call(195.1, 0.0, tolerance=0.32),
        call(195.45, -0.7, tolerance=0.32),
    ]
    assert (
        player.open_item.call_args_list == [call("Search body", single_stack=True)] * 2
    )
