"""Two independent native lobby controls for author-side input-planner calibration."""

import json
import os
import subprocess
import sys
import time
from contextlib import ExitStack
from pathlib import Path

from verifier.application.desktop import desktop, input_event, visible_text
from verifier.application.media import record_frame


def main(directory: Path) -> None:
    """Draw two live lobby controls and verify the planner's ordinary click across seats.

    Args:
        directory: Author calibration directory mounted from the trusted host.
    """
    scene = directory / "lobby.tcl"
    scene.write_text(
        "wm geometry . 1280x720+0+0\nwm overrideredirect . 1\n"
        "label .heading -text {Squad room} -font {{DejaVu Sans} 34}\n"
        "place .heading -x 480 -y 90\n"
        "button .ready -text Ready -font {{DejaVu Sans} 30} "
        "-command {.ready configure -text {Ready confirmed}}\n"
        "place .ready -x 380 -y 370 -width 500 -height 125\n"
    )
    start = time.monotonic_ns()
    with ExitStack() as stack:
        views = [
            stack.enter_context(desktop(f"seat{n}", 194 + n, 1280, 720, directory))
            for n in range(2)
        ]
        for view in views:
            child = subprocess.Popen(
                ["wish", str(scene)],
                stdin=subprocess.DEVNULL,
                env={
                    **os.environ,
                    "DISPLAY": f":{view.number}",
                    "XAUTHORITY": str(view.authority),
                },
            )
            stack.callback(child.wait, 5)
            stack.callback(child.terminate)
        time.sleep(0.25)
        for i, view in enumerate(views):
            record_frame(view, directory, start, f"before-{i}")
        (directory / "ready").touch()
        request = directory / "moves.json"
        until = time.monotonic() + 90
        while not request.exists() and time.monotonic() < until:
            time.sleep(0.1)
        moves = json.loads(request.read_text())
        for move in moves:
            if move["op"] != "click" or move["button"] != 1:
                raise ValueError("Use an ordinary button click for this calibration")
            input_event(
                views[move["slot"]],
                ("mousemove", str(move["x"]), str(move["y"]), "click", "1"),
            )
        for i, view in enumerate(views):
            frame = record_frame(view, directory, start, f"after-{i}")
            lines = visible_text(directory / frame.relative_path)
            assert ("Ready confirmed" in [line.text for line in lines]) == (i == 0)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
