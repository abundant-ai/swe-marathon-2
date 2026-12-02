"""Navigate native lobby controls using the game's own visible interface."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, replace
from pathlib import Path

from verifier.application.controller import Room
from verifier.application.desktop import TextLine, visible_text
from verifier.application.media import FrameRecord


@dataclass(frozen=True)
class Screen:
    """Captured pixels and independently transcribed UI text for one client."""

    file: Path
    frame: FrameRecord
    lines: tuple[TextLine, ...]
    engine: dict | None = None
    launch_id: str | None = None

    @property
    def words(self) -> str:
        """Return visible wording in OCR reading order."""
        return "\n".join(line.text for line in self.lines)


def sample(room: Room, slot: int, *, read_labels: bool = True) -> Screen:
    """Read a live display into a private host frame and a text layout.

    Args:
        room: Trusted native worker controller.
        slot: Independently launched player's seat.
        read_labels: Run text recognition when the next interaction needs a visible label.

    Returns:
        The frame and OCR results from that same frame.
    """
    item = room.send(slot, "frame")
    record = FrameRecord(**{key: item[key] for key in FrameRecord.__dataclass_fields__})
    path = room.root / record.relative_path
    return Screen(
        path,
        record,
        visible_text(path) if read_labels else (),
        item.get("engine"),
        item.get("launch_id"),
    )


def locate(screen: Screen, pattern: re.Pattern[str]) -> tuple[int, int] | None:
    """Find a single readable control on this frame, using its visible text bounds.

    Args:
        screen: Current native game screen.
        pattern: Verifier-controlled control wording.

    Returns:
        A click point for an unambiguous match, otherwise None.
    """
    matches = [line for line in screen.lines if pattern.fullmatch(line.text.strip())]
    if len(matches) == 1:
        item = matches[0]
        return ((item.left + item.right) // 2, (item.top + item.bottom) // 2)
    return None


def wait_control(
    room: Room,
    slot: int,
    pattern: re.Pattern[str],
    timeout: float,
    *,
    click: bool = False,
) -> Screen | None:
    """Wait for an identifiable menu control and optionally activate it.

    Args:
        room: Isolated native room controller.
        slot: Independent native client.
        pattern: Visible wording for the target.
        timeout: Maximum seconds to wait for loading or replication.
        click: Whether to send a normal pointer click once located.

    Returns:
        The frame immediately before interaction, or None if the control never appeared.
    """
    stop = time.monotonic() + timeout
    previous = None
    lines: tuple[TextLine, ...] = ()
    while True:
        screen = sample(room, slot, read_labels=False)
        if screen.frame.sha256 != previous:
            lines = visible_text(screen.file)
            if locate(replace(screen, lines=lines), pattern) is None:
                lines = visible_text(screen.file, enlarge=True)
            previous = screen.frame.sha256
        screen = replace(screen, lines=lines)
        point = locate(screen, pattern)
        if point is not None:
            if click:
                room.send(slot, "click", x=point[0], y=point[1])
            return screen
        if time.monotonic() >= stop:
            return None
        time.sleep(0.25)
