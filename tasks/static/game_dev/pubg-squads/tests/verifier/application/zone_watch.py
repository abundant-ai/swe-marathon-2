"""Follow both native clients from first control through the final contraction on the host clock."""

from __future__ import annotations

import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from functools import partial
from itertools import pairwise
from pathlib import Path

from verifier.application.desktop import input_event, visible_text
from verifier.application.map_registration import map_labels
from verifier.application.media import record_frame
from verifier.application.room import Client
from verifier.checks.test_zone import (
    CLOSURE,
    PHASES,
    SAMPLE_TIMES,
    Circle,
    ZoneFrame,
    phase_index,
)

CHECKPOINTS = (*SAMPLE_TIMES, CLOSURE - 0.15, CLOSURE + 0.45)


@dataclass
class ZoneWatch:
    """One trusted clock watcher owned by a single private room."""

    stop: threading.Event
    thread: threading.Thread
    failures: list[str]
    last_ready_ns: list[int]

    def close(self) -> None:
        """Stop and join the sampler before any native clients or evidence directories are removed."""
        self.stop.set()
        self.thread.join(timeout=4)
        if self.thread.is_alive():
            raise RuntimeError("Native zone sampler did not terminate")


class WorldBoundaryUnavailable(RuntimeError):
    """The scene did not expose a suitable contracting primitive for measurement."""


def map_pair(
    root: Path, clients: tuple[Client, Client], origin_ns: int, index: int
) -> list[dict]:
    """Open both players' real maps and capture the same checkpoint from each desktop.

    Args:
        root: Private room directory for the real screen captures.
        clients: Two independently connected players on opposite squads.
        origin_ns: Round start observed on the supervisor clock.
        index: Unique schedule checkpoint for these captures.

    Returns:
        Both timestamped native map captures with the corresponding world views when requested.
    """

    def capture(seat: tuple[int, Client]) -> dict:
        """Capture one map, then return the player to the world.

        Args:
            seat: Stable observer index and the native client.

        Returns:
            The map frame and optional world view captured from the same live desktop.
        """
        number, client = seat
        world = None
        if index <= 0 or (index < 30 and index % 6 in (1, 4)) or index in (17, 23, 29):
            world = asdict(
                record_frame(
                    client.display, root, origin_ns, f"zone-world-{index}-{number}"
                )
            )
        close_map = index >= 0
        input_event(client.display, ("key", "m"))
        try:
            time.sleep(0.16)
            frame = record_frame(
                client.display, root, origin_ns, f"zone-map-{index}-{number}"
            )
            if index < 0:
                close_map = bool(map_labels(visible_text(root / frame.relative_path)))
            return {**asdict(frame), "world": world}
        finally:
            if close_map:
                input_event(client.display, ("key", "Escape"))

    with ThreadPoolExecutor(max_workers=2) as workers:
        return list(workers.map(capture, enumerate(clients)))


def opened_playable_maps(root: Path, maps: list[dict]) -> bool:
    """Recognize the visible effect of the map key on both native desktops.

    Args:
        root: Directory containing original verifier-owned map and world captures.
        maps: Paired frames from opening the map through each player's normal input.

    Returns:
        True when both players can open the labelled map from a different world view.
    """
    if len(maps) != 2:
        return False
    for view in maps:
        world = view.get("world")
        if not world or world["sha256"] == view["sha256"]:
            return False
        labels = map_labels(visible_text(root / view["relative_path"]))
        if len(labels) < 2:
            return False
        before = visible_text(root / world["relative_path"])
        previous = map_labels(before)
        landmarks_unchanged = all(
            name in previous and abs(previous[name] - point) <= 3
            for name, point in labels.items()
        )
        if landmarks_unchanged or re.search(
            r"\b(?:loading|connecting|waiting for players|cancel ready|ready up)\b",
            " ".join(line.text for line in before),
            re.IGNORECASE,
        ):
            return False
    return True


def opening_hud(text: str) -> bool:
    """Recognize a running round clock alongside a player's live HUD.

    Args:
        text: OCR lines from the player's whole native desktop.

    Returns:
        Whether the view displays a zone timer and separate information about active play.
    """
    clock = re.search(
        r"\b\d{1,2}\s*:\s*\d{2}\b|\b\d{1,2}\s*(?:sec(?:onds?)?|s)\b",
        text,
        re.IGNORECASE,
    )
    active = re.search(
        r"\b(?:HP|health|alive|survivors?|ammo|rounds left|remaining players)\b",
        text,
        re.IGNORECASE,
    )
    lobby = re.search(
        r"\b(?:unready|ready up|cancel ready|starting in|waiting for players)\b",
        text,
        re.IGNORECASE,
    )
    return bool(clock and active and not lobby)


def capture_opening(
    seat: tuple[int, Client],
    *,
    attempt: int,
    root: Path,
) -> tuple[int, bool, str]:
    """Capture a native opening view and read the public player clock.

    Args:
        seat: Private observer number and its native rendering process.
        attempt: Chronological capture index before the round opens.
        root: Private directory for the original frames.

    Returns:
        Host time, visible HUD recognition, and original frame path.
    """
    idx, player = seat
    record = record_frame(player.display, root, 0, f"zone-opening-{attempt}-{idx}")
    words = "\n".join(line.text for line in visible_text(root / record.relative_path))
    return (
        record.elapsed_ns,
        opening_hud(words),
        record.relative_path,
    )


def start_watch(root: Path, clients: tuple[Client, Client]) -> ZoneWatch:
    """Begin sampling before the last ready input, anchoring time to first confirmed control.

    Args:
        root: Private output location for the real-time observations.
        clients: Two native observers admitted on different squads.

    Returns:
        A sampler attached to those two real processes and the host clock.
    """
    stop = threading.Event()
    failures = []
    last_ready_ns: list[int] = []

    def work() -> None:
        """Record both native player views at each checkpoint on the supervisor clock."""
        try:
            started = None
            index = 0
            attempt = 0
            previous_view_ns = None
            deadline = time.monotonic() + 540
            with (root / "zone-samples.jsonl").open("x") as out:
                while not stop.wait(0.04) and time.monotonic() < deadline:
                    now = time.monotonic()
                    opening_maps = None
                    if started is None:
                        with ThreadPoolExecutor(max_workers=2) as pool:
                            views = list(
                                pool.map(
                                    partial(
                                        capture_opening, attempt=attempt, root=root
                                    ),
                                    enumerate(clients),
                                )
                            )
                        attempt += 1
                        observed_ns = max(v[0] for v in views)
                        hud_seen = all(v[1] for v in views)
                        expected_ns = (
                            last_ready_ns[-1] + 5_000_000_000 if last_ready_ns else None
                        )
                        timer_due = (
                            expected_ns is not None and observed_ns >= expected_ns
                        )
                        with (root / "zone-opening.jsonl").open("a") as evidence:
                            evidence.write(
                                json.dumps(
                                    {
                                        "views": views,
                                        "last_ready_ns": last_ready_ns[-1]
                                        if last_ready_ns
                                        else None,
                                    }
                                )
                                + "\n"
                            )
                        candidate_ns = (
                            (previous_view_ns + observed_ns) // 2
                            if previous_view_ns
                            else observed_ns
                        )
                        if not hud_seen:
                            if timer_due:
                                opening_maps = map_pair(
                                    root, clients, candidate_ns, -attempt
                                )
                            if opening_maps is None or not opened_playable_maps(
                                root, opening_maps
                            ):
                                previous_view_ns = observed_ns
                                continue
                        origin_ns = candidate_ns
                        (root / "zone-origin.json").write_text(
                            json.dumps(
                                {
                                    "origin_ns": origin_ns,
                                    "hud": hud_seen,
                                    "paired_map_inputs": opening_maps is not None,
                                }
                            )
                        )
                        started = origin_ns / 1e9
                        now = time.monotonic()
                    elapsed = now - started
                    if elapsed < CHECKPOINTS[index]:
                        continue
                    instant_ns = (
                        observed_ns if opening_maps is not None else time.monotonic_ns()
                    )
                    if opening_maps is not None:
                        elapsed = (instant_ns - origin_ns) / 1e9
                    # The two late world samples are less than a second apart. Capture the map at closure.
                    maps = (
                        []
                        if index == len(CHECKPOINTS) - 2
                        else opening_maps
                        if opening_maps is not None
                        else map_pair(root, clients, origin_ns, index)
                    )
                    out.write(
                        json.dumps(
                            {
                                "seconds": elapsed,
                                "host_ns": instant_ns,
                                "maps": maps,
                                "actors": [c.name for c in clients],
                            },
                            separators=(",", ":"),
                        )
                        + "\n"
                    )
                    out.flush()
                    index += 1
                    if index == len(CHECKPOINTS):
                        return
            if not stop.is_set():
                failures.append(
                    "Timed out waiting for the opening round HUD or the final closure"
                )
        except (
            OSError,
            ValueError,
            TypeError,
            KeyError,
            IndexError,
            RuntimeError,
        ) as error:
            failures.append(str(error))

    thread = threading.Thread(target=work, name="native-zone-clock", daemon=True)
    thread.start()
    return ZoneWatch(stop, thread, failures, last_ready_ns)


def measured_walls(records: list[dict], observer: int) -> tuple[Circle, ...]:
    """Identify a changing large circular world component without consulting the required schedule.

    Args:
        records: Time-ordered private snapshots from two real clients.
        observer: Index of the local screen whose physical observations should be measured.

    Returns:
        Horizontal positions and radii in metres. Ambiguous world geometry is unresolved.
    """
    histories = {}
    for i, record in enumerate(records):
        for obj in record["worlds"][observer].get("broad_shapes", []):
            try:
                x, y, _ = obj["origin"]
                a, b, _ = obj["half_size"]
                circle = Circle(x / 100, y / 100, (a + b) / 200)
                histories.setdefault(obj["object"], {})[i] = circle
            except (KeyError, TypeError, ValueError):
                continue
    changing = []
    for samples in histories.values():
        if 0 not in samples or len(samples) < len(records) - 2:
            continue
        values = [p.radius for p in samples.values()]
        if values[0] < max(values) * 0.95 or values[-1] > values[0] * 0.12:
            continue
        if sum(v - u > 2 for u, v in pairwise(values)) > 1:
            continue
        changing.append(samples)
    if len(changing) != 1:
        raise WorldBoundaryUnavailable(
            "World samples did not identify one independently measurable contracting boundary"
        )
    wall = changing[0]
    circles = []
    for i, row in enumerate(records):
        if i in wall:
            circles.append(wall[i])
        elif (
            len(circles) >= 2
            and row["seconds"] >= CLOSURE
            and circles[-1].radius <= 1.0
        ):
            previous, last = circles[-2:]
            shrink = previous.radius - last.radius
            tail = last.radius / shrink if shrink > 0 else 0.0
            circles.append(
                Circle(
                    last.x + (last.x - previous.x) * tail,
                    last.y + (last.y - previous.y) * tail,
                    0.0,
                )
            )
        else:
            raise WorldBoundaryUnavailable(
                "The native boundary was missing before closure"
            )
    return tuple(circles)


def native_frames(records: list[dict]) -> tuple[ZoneFrame, ...]:
    """Combine independently observed round geometry for both clients.

    Args:
        records: Completed time series recorded by the room watcher.

    Returns:
        Pairs of measured circles and the next independently observed settled geometry.
        The latter supports trajectory comparisons. Reading the declared white map
        destination is a distinct visual or map-pixel check.
    """
    if len(records) != len(CHECKPOINTS):
        raise RuntimeError("A real full-length round has not been observed")
    a, b = measured_walls(records, 0), measured_walls(records, 1)
    output = []
    for i, row in enumerate(records):
        end = PHASES[phase_index(row["seconds"])][2]
        closest = min(range(len(a)), key=lambda j: abs(records[j]["seconds"] - end))
        output.append(ZoneFrame(row["seconds"], a[i], b[i], a[closest]))
    return tuple(output)
