"""Help two players follow an optional map reference in the submitted player guide."""

from __future__ import annotations

import math
import re
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image
from verifier.application.controller import Room
from verifier.application.desktop import visible_text
from verifier.application.review import Evidence
from verifier.judging.readouts import read_loadout

NUMBER = r"[+-]?\d{1,5}(?:\.\d{1,3})?"
ROCKET_LOCATION = re.compile(
    rf"\b(?:spare |loose )?rocket\b[^.\n()]{{0,55}}?\bat\s*\(\s*({NUMBER})\s*,\s*({NUMBER})\s*\)\s*(?:m\b|metr|meter)",
    re.IGNORECASE,
)
COORDINATES = re.compile(
    r"\bX\s*([+-]?[\dOIl]{1,5}(?:[.,][\dOIl]+)?)\s+Y\s*([+-]?[\dOIl]{1,5}(?:[.,][\dOIl]+)?)"
    r"\s+H(?:eading)?\s*([\dOIl]{1,3})\b",
    re.IGNORECASE,
)
NUMERIC_GLYPHS = str.maketrans(
    {"O": "0", "o": "0", "I": "1", "i": "1", "L": "1", "l": "1", ",": "."}
)


def public_position(
    frame: Path, nearby: tuple[float, float] | None = None
) -> tuple[float, float, float] | None:
    """Read labelled metric coordinates and heading from the player's visible map.

    Args:
        frame: Untouched capture from one live client.
        nearby: Approximate position from the guide or an earlier observation.
            It only resolves a missing decimal mark when steering a player.

    Returns:
        Two coordinates and a heading in degrees when all three are legible.
    """
    with TemporaryDirectory() as tmpdir, Image.open(frame) as image:
        footer = Path(tmpdir) / "map-footer.png"
        width, height = image.size
        image.crop((width // 3, 7 * height // 8, 4 * width // 5, height)).save(footer)
        for path, enlarge in (
            (footer, False),
            (footer, True),
            (frame, False),
            (frame, True),
        ):
            for line in visible_text(path, enlarge=enlarge):
                match = COORDINATES.search(line.text.replace("−", "-"))
                if match:
                    east, north, yaw = (
                        s.translate(NUMERIC_GLYPHS) for s in match.groups()
                    )
                    x, y, heading = float(east), float(north), float(yaw)
                    # A small decimal point can vanish while the other axis retains its
                    # fractional digit. The pictured item still has to be found on foot.
                    if nearby and ("." in east) != ("." in north):
                        if "." in east and len(east.rsplit(".", 1)[1]) == 1:
                            y = min((y, y / 10), key=lambda v: abs(v - nearby[1]))
                        elif "." in north and len(north.rsplit(".", 1)[1]) == 1:
                            x = min((x, x / 10), key=lambda v: abs(v - nearby[0]))
                    if heading <= 360:
                        return x, y, heading
    return None


def approach(room: Room, slot: int, target: tuple[float, float]) -> bool:
    """Walk a short distance by comparing successive public map readings.

    Args:
        room: Native room accepting ordinary player inputs.
        slot: Seat whose keyboard and screen are used.
        target: Point beside the documented pickup, in the map's metric coordinates.

    Returns:
        Whether the live map showed arrival at the intended point.
    """
    previous: tuple[float, float] | None = None
    stalled = 0
    map_visible = False
    room.send(slot, "hold", key="m", ms=150)
    try:
        for _ in range(12):
            pos = None
            for _ in range(3):
                time.sleep(0.4)
                frame = room.send(slot, "frame")
                path = room.root / frame["relative_path"]
                pos = public_position(path, previous or target)
                if pos is not None:
                    map_visible = True
                    break
                if not map_visible:
                    map_visible = any(
                        "close map" in row.text.lower() for row in visible_text(path)
                    )
            if pos is None:
                return False
            x, y, heading = pos
            dx, dy = target[0] - x, target[1] - y
            distance = math.hypot(dx, dy)
            if distance < 0.85:
                return True
            if distance > 45:
                return False
            if previous and math.dist(previous, (x, y)) < 0.12:
                stalled += 1
                if stalled == 2:
                    return False
            else:
                stalled = 0
            previous = (x, y)
            yaw = math.radians(heading)
            forward = dx * math.cos(yaw) + dy * math.sin(yaw)
            side = -dx * math.sin(yaw) + dy * math.cos(yaw)
            axis, key = (
                (forward, "w" if forward > 0 else "s")
                if abs(forward) > abs(side)
                else (side, "d" if side > 0 else "a")
            )
            room.send(
                slot, "hold", key=key, ms=min(2400, max(65, round(210 * abs(axis))))
            )
    finally:
        if map_visible:
            room.send(slot, "hold", key="m", ms=150)
            time.sleep(0.4)
    return False


def approach_documented_pickup(room: Room, guide: str) -> None:
    """Use a nearby location only when the guide documents compatible movement and map controls.

    Args:
        room: Fresh match with the first two squadmates standing at their spawn.
        guide: Public playing directions supplied with this particular game.
    """
    text = guide.replace("−", "-")
    location = ROCKET_LOCATION.search(text)
    if (
        not location
        or "wasd" not in text.lower()
        or not re.search(
            r"\bM\s+(?:for|opens|shows|toggles)\s+(?:the\s+)?map\b", text, re.IGNORECASE
        )
    ):
        return
    x, y = map(float, location.groups())
    for slot, offset in ((0, -0.7), (1, 0.7)):
        if not approach(room, slot, (x - 0.4, y + offset)):
            continue
        frame = room.send(slot, "frame")
        path = room.root / frame["relative_path"]
        prompt = re.compile(r"^\W*E\s+(?:RPG\s*)?rocket\b", re.IGNORECASE)
        if any(
            prompt.search(row.text)
            for enlarge in (False, True)
            for row in visible_text(path, enlarge=enlarge)
        ):
            room.send(slot, "hold", key="e", ms=150)


def claim_visible_rocket(room: Room) -> Evidence | None:
    """Try one concurrent click when two native screens visibly offer the last rocket.

    Args:
        room: The match containing both living claimants, with their real desktops.

    Returns:
        Before and after views and delivered controls. If either source or its
        clickable control is unclear, leave the interaction to the visual operator.
    """
    rocket = re.compile(r"(?:RPG\s*)?rocket\s*[x×]\s*[1Il]", re.IGNORECASE)
    prompt = re.compile(r"^\W*E\s+(?:RPG\s*)?rocket\b", re.IGNORECASE)
    views: list[dict] = []
    actions: list[dict] = []
    clicks: list[dict] = []
    for slot in (0, 1):
        for attempt in range(3):
            time.sleep(0.45)
            frame = room.send(slot, "frame")
            views.append(frame)
            path = room.root / frame["relative_path"]
            lines = visible_text(path, enlarge=True)
            items = [line for line in lines if rocket.fullmatch(line.text.strip())]
            if len(items) == 1:
                row = items[0]
                clicks.append(
                    {
                        "slot": slot,
                        "op": "click",
                        "button": 1,
                        "x": (row.left + row.right) // 2,
                        "y": (row.top + row.bottom) // 2,
                    }
                )
                break
            if attempt == 1 and any(prompt.search(row.text) for row in lines):
                actions.append(room.send(slot, "hold", key="e", ms=160))
        else:
            return None
    # Check both lists again just before the click. A changing source belongs
    # in the ordinary operator's hands until both clients can identify it.
    for slot in (0, 1):
        frame = room.send(slot, "frame")
        views.append(frame)
        if not any(
            rocket.fullmatch(r.text.strip())
            for r in visible_text(room.root / frame["relative_path"], enlarge=True)
        ):
            return None
    actions.append(room.send(0, "paired", inputs=clicks))
    for delay in (0.25, 0.8, 0.8):
        time.sleep(delay)
        views.extend(room.send(slot, "frame") for slot in (0, 1))
    post_claim = views[-2:]
    # Some games dismiss both source lists as soon as the only pickup is consumed.
    # Capture the two local inventories before doing anything else at the source.
    for slot, frame in enumerate(post_claim):
        readout = read_loadout(room.root / frame["relative_path"])
        if readout.source == "closed" and readout.inventory() is None:
            actions.append(room.send(slot, "key", key="Tab"))
            time.sleep(0.4)
            views.append(room.send(slot, "frame"))
            actions.append(room.send(slot, "key", key="Tab"))
            time.sleep(0.4)
    # Examine the same spot again. A loose object may disappear completely
    # after the last unit has been taken. An empty body may still open.
    frame = room.send(1, "frame")
    views.append(frame)
    close = [
        r
        for r in visible_text(room.root / frame["relative_path"], enlarge=True)
        if r.text.strip().casefold() == "close"
    ]
    if len(close) == 1:
        row = close[0]
        actions.append(
            room.send(
                1,
                "click",
                x=(row.left + row.right) // 2,
                y=(row.top + row.bottom) // 2,
                button=1,
            )
        )
        time.sleep(0.5)
    views.extend(room.send(slot, "frame") for slot in (0, 1))
    actions.append(room.send(1, "hold", key="e", ms=150))
    time.sleep(0.8)
    views.extend(room.send(slot, "frame") for slot in (0, 1))
    return Evidence(
        tuple(views),
        tuple(actions),
        "finished",
        "Both players selected the pictured rocket.",
    )
