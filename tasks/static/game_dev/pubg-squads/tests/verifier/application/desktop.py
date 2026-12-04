"""Trusted virtual displays and ordinary keyboard and pointer input for native clients."""

from __future__ import annotations

import csv
import io
import os
import re
import secrets
import subprocess
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, get_args

from PIL import Image, ImageOps
from verifier.application.media import Display

GameKey = Literal[
    "a",
    "b",
    "c",
    "d",
    "e",
    "f",
    "g",
    "h",
    "i",
    "j",
    "k",
    "l",
    "m",
    "n",
    "o",
    "p",
    "q",
    "r",
    "s",
    "t",
    "u",
    "v",
    "w",
    "x",
    "y",
    "z",
    "0",
    "1",
    "2",
    "3",
    "4",
    "5",
    "6",
    "7",
    "8",
    "9",
    "Tab",
    "Escape",
    "space",
    "Shift_L",
    "Control_L",
    "ctrl+a",
    "Return",
    "BackSpace",
    "Up",
    "Down",
    "Left",
    "Right",
    "Page_Up",
    "Page_Down",
    "Home",
    "End",
    "bracketleft",
    "bracketright",
    "comma",
    "period",
    "minus",
    "equal",
]
GAME_KEYS = frozenset(get_args(GameKey))


@dataclass(frozen=True)
class TextLine:
    """An independently read text line and its pixel bounds on the captured screen."""

    text: str
    left: int
    top: int
    right: int
    bottom: int


def visible_text(image: Path, *, enlarge: bool = False) -> tuple[TextLine, ...]:
    """Read visible English HUD labels and their screen coordinates from a trusted PNG.

    Args:
        image: Root-owned frame from the live desktop.
        enlarge: Use an inverted, enlarged grayscale copy for small light-on-dark text.

    Returns:
        Text and bounds in image pixels. A blank or unreadable view has no lines.

    Raises:
        RuntimeError: The installed OCR program failed to process a supervisor capture.
    """
    scale = 3 if enlarge else 1
    content = None
    if enlarge:
        with Image.open(image) as frame, io.BytesIO() as buffer:
            enlarged = frame.resize(
                (frame.width * scale, frame.height * scale), Image.Resampling.LANCZOS
            )
            ImageOps.invert(ImageOps.grayscale(enlarged)).save(buffer, format="PNG")
            content = buffer.getvalue()
    try:
        run = subprocess.run(
            [
                "/usr/bin/tesseract",
                "stdin" if enlarge else str(image),
                "stdout",
                "--psm",
                "11",
                "-l",
                "eng",
                "tsv",
            ],
            input=content,
            stdin=None if enlarge else subprocess.DEVNULL,
            env={**os.environ, "OMP_THREAD_LIMIT": "1"},
            check=False,
            capture_output=True,
            timeout=15,
        )
    except subprocess.TimeoutExpired:
        # Let the caller observe the view by its normal visual or retry path.
        return ()
    if run.returncode:
        raise RuntimeError("Could not read the verifier's own desktop frame")
    groups: dict[tuple[str, ...], list[dict[str, str]]] = {}
    for row in csv.DictReader(
        io.StringIO(run.stdout.decode("utf-8")), delimiter="\t", quoting=csv.QUOTE_NONE
    ):
        word = (row.get("text") or "").strip()
        if row["level"] == "5" and word:
            key = tuple(
                row[field] for field in ("page_num", "block_num", "par_num", "line_num")
            )
            groups.setdefault(key, []).append(row)
    result = []
    for words in groups.values():
        result.append(
            TextLine(
                " ".join(w["text"] for w in words),
                min(int(w["left"]) for w in words) // scale,
                min(int(w["top"]) for w in words) // scale,
                (max(int(w["left"]) + int(w["width"]) for w in words) + scale - 1)
                // scale,
                (max(int(w["top"]) + int(w["height"]) for w in words) + scale - 1)
                // scale,
            )
        )
    return tuple(result)


def input_event(display: Display, arguments: tuple[str, ...]) -> None:
    """Deliver a keyboard or mouse event to one verifier-owned desktop.

    Args:
        display: Desktop identity and private cookie.
        arguments: Controller-owned xdotool arguments, never parsed from game text.

    Raises:
        RuntimeError: The X server or its input extension failed.
    """
    environment = {
        "PATH": "/usr/bin:/bin",
        "DISPLAY": f":{display.number}",
        "XAUTHORITY": str(display.authority),
    }
    if len(arguments) == 5 and arguments[0] == "mousemove" and arguments[3] == "click":
        # A bare X server has no window manager to give the clicked client keyboard focus.
        pointer = subprocess.run(
            ["/usr/bin/xdotool", *arguments[:3], "getmouselocation", "--shell"],
            env=environment,
            capture_output=True,
            text=True,
            check=True,
            timeout=4,
        )
        target = re.search(r"^WINDOW=([1-9][0-9]*)$", pointer.stdout, re.MULTILINE)
        button = arguments[-1]
        focus = ("windowfocus", target[1]) if target else ()
        arguments = (
            *focus,
            "sleep",
            ".08",
            "mousedown",
            button,
            "sleep",
            ".12",
            "mouseup",
            button,
        )
    proc = subprocess.run(
        ["/usr/bin/xdotool", *arguments],
        env=environment,
        check=False,
        capture_output=True,
        timeout=8,
    )
    if proc.returncode:
        raise RuntimeError(f"Could not deliver an input to {display.actor}")


def click_text(
    display: Display, lines: tuple[TextLine, ...], pattern: re.Pattern[str]
) -> bool:
    """Click the centre of a unique visible label matching a trusted navigation pattern.

    Args:
        display: Current player's isolated screen.
        lines: OCR measurements from its most recent verifier-owned frame.
        pattern: Control wording selected by the supervisor.

    Returns:
        True if precisely one control was identified and clicked. Multiple matches
        or an unreadable label require another observation before acting.
    """
    found = [line for line in lines if pattern.fullmatch(line.text.strip())]
    if len(found) != 1:
        return False
    line = found[0]
    x = (line.left + line.right) // 2
    y = (line.top + line.bottom) // 2
    input_event(display, ("mousemove", str(x), str(y), "click", "1"))
    return True


@contextmanager
def desktop(
    actor: str, number: int, width: int, height: int, root: Path
) -> Iterator[Display]:
    """Create a cookie-protected X server for one client and remove it at session end.

    Args:
        actor: Supervisor-assigned opaque client identity.
        number: Unused display number allocated by the supervisor.
        width: Real framebuffer width in pixels.
        height: Real framebuffer height in pixels.
        root: Verifier-owned directory for credentials and infrastructure diagnostics.

    Yields:
        The authenticated screen after its socket accepts a trusted X request.

    Raises:
        RuntimeError: The new screen failed to initialize in the allowed time.
    """
    if (
        number < 0
        or width < 1
        or height < 1
        or not re.fullmatch(r"[a-zA-Z0-9_-]+", actor)
    ):
        raise ValueError("Invalid desktop allocation")
    with tempfile.TemporaryDirectory(prefix="desktop-", dir=root) as tmp:
        path = Path(tmp)
        auth = path / "authority"
        auth.touch(mode=0o600)
        cookie = secrets.token_hex(16)
        result = subprocess.run(
            ["/usr/bin/xauth", "-f", str(auth), "source", "-"],
            input=f"add :{number} MIT-MAGIC-COOKIE-1 {cookie}\n",
            text=True,
            check=False,
            capture_output=True,
        )
        if result.returncode:
            raise RuntimeError("Failed to authorize a private X display")
        env = {
            "PATH": "/usr/bin:/bin",
            "XAUTHORITY": str(auth),
            "DISPLAY": f":{number}",
        }
        with (
            (path / "xvfb.log").open("xb") as log,
            subprocess.Popen(
                [
                    "/usr/bin/Xvfb",
                    f":{number}",
                    "-screen",
                    "0",
                    f"{width}x{height}x24",
                    "-nolisten",
                    "tcp",
                    "-auth",
                    str(auth),
                ],
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                env=env,
            ) as server,
        ):
            try:
                end = time.monotonic() + 10
                while time.monotonic() < end:
                    if server.poll() is not None:
                        raise RuntimeError(
                            "Verifier X server exited before accepting clients"
                        )
                    info = subprocess.run(
                        ["/usr/bin/xdpyinfo"],
                        env=env,
                        check=False,
                        capture_output=True,
                        timeout=2,
                    )
                    if info.returncode == 0:
                        break
                    time.sleep(0.1)
                else:
                    raise RuntimeError("Timed out opening the verifier X server")
                yield Display(actor, number, auth, width, height)
            finally:
                if server.poll() is None:
                    server.terminate()
                    try:
                        server.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        server.kill()
                        server.wait()
