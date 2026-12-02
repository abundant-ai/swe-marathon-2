"""Record two repeatable demonstrations through the packaged game's ordinary eight-player LAN interface."""

from __future__ import annotations

import math
import os
import re
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path
from threading import Barrier

from demo_desktop import (
    BAG_ITEMS,
    BAG_TITLE,
    CARRIED,
    CLOSE_BAG,
    ELIMINATION,
    HOST_BUTTON,
    JOIN_BUTTON,
    READY_BUTTON,
    REMATCH_LABEL,
    ROCKET_RESERVE,
    ROOM_TITLE,
    SQUAD_BUTTONS,
    Player,
    native_players,
    record_pair,
)

PROJECT = Path(__file__).resolve().parents[1]


def together(*controls: Callable[[], object]) -> None:
    """Operate distinct clients concurrently and propagate failure from every participant.

    Args:
        controls: Independent actions, each assigned to a different native desktop.
    """
    with ThreadPoolExecutor(max_workers=len(controls)) as pool:
        futures = [pool.submit(control) for control in controls]
        for future in futures:
            future.result()


def seat_room(players: list[Player]) -> None:
    """Host a fresh LAN on the first screen, join from seven others and choose two squads.

    Args:
        players: Eight independent packaged-game processes, each launched at its menu.
    """
    players[0].find(r"^Host a room$", timeout=110, click=True, region=HOST_BUTTON)
    players[0].find(r"SQUAD ROOM", timeout=60, region=ROOM_TITLE)
    for player in players[1:]:
        player.find(r"^Join room$", timeout=90, click=True, region=JOIN_BUTTON)
        player.find(r"SQUAD ROOM", timeout=50, region=ROOM_TITLE)
    for i, player in enumerate(players):
        player.find(rf"^Squad 0{i // 4 + 1}$", click=True, region=SQUAD_BUTTONS)


def start_round(players: list[Player]) -> float:
    """Ready all clients and wait for their ordinary transition from lobby to the map.

    Args:
        players: Two complete squads in the common room.

    Returns:
        Wall-clock time at which the survivor's HUD first shows their health.
    """
    together(
        *(partial(p.find, r"^Ready$", 15, True, region=READY_BUTTON) for p in players)
    )
    players[0].find(r"HP\s+100", timeout=35, region=(415, 633, 165, 42))
    return time.monotonic()


def take_starter(
    player: Player, x: float, y: float, picks: tuple[tuple[int, str], ...]
) -> None:
    """Walk to the visible supplies near a squad's shelter and take the requested stacks.

    Args:
        player: Native player collecting equipment solely via its interaction menu.
        x: Shelter's centre X from the project map, in metres.
        y: Shelter's centre Y, in metres.
        picks: Item index on the supply row and its visible label.
    """
    for index, label in picks:
        player.walk_to(
            x + 4.8 + (index % 4) * 4.6, y - 4.8 + (index // 4) * 5.5, tolerance=0.8
        )
        # The shelter displays loose guns in one row and the matching supplies behind it.
        # Each is more than two interaction radii from the next. Read the world label;
        # picking the sole item in the opened panel is an ordinary click on its button.
        player.open_item(label, single_stack=True)
        if index < 4:
            player.screenshot(PROJECT / f"Demos/Diagnostics/nearby-{index}.png")
        player.input("mousemove", "406", "244", "click", "1")
        expected = (
            rf"[12]\s+{label}\s+[0Oo]"
            if index < 4
            else r"Rockets\s+1\b"
            if index == 6
            else rf"{label}\s+30\b"
        )
        player.find(expected, timeout=8, region=CARRIED)
        carried = " ".join(
            row.text for row in player.lines(enlarge=True, region=CARRIED)
        )
        print(
            f"Seat {player.seat} took supply {index}; visible inventory: {carried}",
            flush=True,
        )
        player.input("key", "e")
        deadline = time.monotonic() + 5
        while any("Nearby loot" in row.text for row in player.lines(region=BAG_TITLE)):
            if time.monotonic() > deadline:
                raise RuntimeError(
                    f"Seat {player.seat} could not close the loose-loot panel"
                )
            time.sleep(0.12)
        if index < 4:
            time.sleep(0.30)
            player.screenshot(PROJECT / f"Demos/Diagnostics/equipped-{index}.png")


def click_last(first: Player, second: Player) -> None:
    """Click the final rocket simultaneously in both native body menus.

    Args:
        first: Living player searching this body from one side.
        second: Living player with the same shared bag open on a second screen.
    """
    barrier = Barrier(2)

    def claim(player: Player) -> None:
        """Find the one remaining rocket and click it after both screens are ready.

        Args:
            player: Player who already has the bag open.
        """
        row = player.find(r"RPG rocket\s+[xX]\s*1", region=BAG_ITEMS)
        player.input("mousemove", str(row.x), str(row.y))
        barrier.wait(timeout=15)
        player.input("click", "1")

    together(partial(claim, first), partial(claim, second))
    totals = []
    deadline = time.monotonic() + 7
    while time.monotonic() < deadline:
        totals = []
        for player in (first, second):
            rows = player.lines(enlarge=True, region=ROCKET_RESERVE)
            readouts = [
                int(match[1])
                for row in rows
                if (match := re.fullmatch(r"Rockets\s*(\d+)", row.text, re.IGNORECASE))
            ]
            if len(readouts) == 1:
                totals.append(readouts[0])
        if sorted(totals) == [0, 1]:
            break
        time.sleep(0.15)
    for player in (first, second):
        player.screenshot(PROJECT / f"Demos/Diagnostics/shared-claim-{player.seat}.png")
    if sorted(totals) != [0, 1]:
        raise RuntimeError(
            f"The paired inventories showed an unexpected division of the last rocket: {totals}"
        )
    print(f"Last rocket after the simultaneous clicks: {totals}.", flush=True)


def record_village(player: Player, destination: Path) -> None:
    """Record a squadmate's normal shoulder-camera view as they cross the village road.

    Args:
        player: A third native client who is free to explore during the bag demonstration.
        destination: Author-requested MP4 path outside the two deliverable recordings.
    """
    player.walk_to(208, -4.8, tolerance=0.8)
    player.open_item("SCAR", single_stack=True)
    player.input("mousemove", "406", "244", "click", "1")
    player.find(r"SCAR", region=CARRIED)
    player.input("key", "e")
    time.sleep(0.5)
    player.screenshot(PROJECT / "Demos/Diagnostics/roadside-scout.png")
    output = destination.with_suffix(".partial.mp4")
    with subprocess.Popen(
        [
            "ffmpeg",
            "-nostdin",
            "-y",
            "-loglevel",
            "error",
            "-f",
            "x11grab",
            "-draw_mouse",
            "0",
            "-video_size",
            "1280x720",
            "-framerate",
            "20",
            "-i",
            player.display,
            "-t",
            "16",
            "-c:v",
            "libx264",
            "-threads",
            "2",
            "-preset",
            "veryfast",
            "-crf",
            "20",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            str(output),
        ],
        env=player.env,
    ) as recording:
        time.sleep(1.2)
        player.input("keydown", "w", "sleep", "2.0", "keyup", "w")
        player.input("keydown", "d", "sleep", "1.8", "keyup", "d")
        player.input("mousemove_relative", "--", "145", "-12")
        time.sleep(1.0)
        player.screenshot(PROJECT / "Demos/Diagnostics/village-crossing.png")
        player.input("mousedown", "3", "sleep", "1.8", "mouseup", "3")
        player.input("keydown", "w", "sleep", "1.3", "keyup", "w")
        if recording.wait(timeout=30):
            raise RuntimeError("Could not finish the native village capture")
    output.replace(destination)


def open_body(player: Player, x: float, y: float, side: int) -> None:
    """Approach from one side and confirm that the native body inventory opens.

    Args:
        player: Connected desktop controlling this looter.
        x: Last observed carrier X on the public map, in metres.
        y: Last observed carrier Y on the public map, in metres.
        side: Negative for the western visitor, positive for the eastern visitor.
    """
    last_error = ""
    for dx, dy in ((0.9, 0.0), (0.55, 0.7), (0.55, -0.7), (0.35, 0.0)):
        player.walk_to(x + side * dx, y + side * dy, tolerance=0.32)
        try:
            player.open_item("Search body", single_stack=True)
            return
        except RuntimeError as error:
            last_error = str(error)
            titles = " ".join(
                line.text for line in player.lines(region=BAG_TITLE)
            ).lower()
            if "body" in titles and "inventory" in titles:
                return
            if "nearby" in titles:
                player.input("key", "e")
    raise RuntimeError(
        f"Seat {player.seat} could not open the body inventory: {last_error}"
    )


def bag_route(players: list[Player], dest: Path) -> None:
    """Record the shared bag, simultaneous claim, two-slot exchange and return on the east road.

    Args:
        players: Eight players in a fresh lobby.
        dest: Paired recording destination, published after the route finishes.
    """
    empty, carrier, full = players[0], players[1], players[4]
    roadside = (196.0, 0.0)
    carrier_stop: tuple[float, float, float] | None = None
    opposing_stop: tuple[float, float, float] | None = None
    with record_pair(empty, full, dest) as mark:
        start_round(players)
        empty.screenshot(PROJECT / "Demos/Diagnostics/road-and-hills.png")

        def place_carrier() -> None:
            """Wait on the road with the two rifles and spare rocket."""
            nonlocal carrier_stop
            take_starter(
                carrier,
                194,
                0,
                ((0, "AK-47"), (1, "M16"), (5, r"5[.,]?\s*56\s*mm"), (6, "RPG rocket")),
            )
            carrier_stop = carrier.walk_to(*roadside, tolerance=0.40)

        def place_opponent() -> None:
            """Stage an opponent with a loaded game rifle for the recorded encounter."""
            nonlocal opposing_stop
            opponent = players[6]
            take_starter(opponent, 197.4, 143.4, ((1, "M16"), (5, r"5[.,]?\s*56\s*mm")))
            opponent.input("key", "1")
            opponent.input("key", "r")
            opponent.find(r"M16\s+[1-9]\d*\s*/", region=(560, 625, 320, 50))
            opponent.walk_to(203, 139, tolerance=1.4)
            opponent.walk_to(203, 2.5, tolerance=1.2)
            opposing_stop = opponent.walk_to(207.5, 0.0, tolerance=0.4)

        def place_visitor() -> None:
            """Bring two occupied slots to the encounter and check the game's loaded indicator."""
            take_starter(
                full, 197.4, 143.4, ((2, "SCAR"), (3, "RPG"), (6, "RPG rocket"))
            )
            full.input("key", "2", "sleep", ".2", "key", "r")
            full.walk_to(205, 139, tolerance=1.6)
            full.walk_to(205, -1, tolerance=1.6)
            full.walk_to(205, 2, tolerance=1.2)
            full.find(
                r"RPG\s+[1Il|]\s*[/|]\s*[0Oo]", timeout=8, region=(622, 632, 145, 37)
            )

        def keep_squad_in_play(reserve: Player, south: bool) -> None:
            """Walk a spare teammate into the later circles while the two visitors handle the bag.

            Args:
                reserve: The ordinary connected player keeping this squad in the match.
                south: Whether the route starts by the second squad's shelter.
            """
            if south:
                reserve.walk_to(205, 139, tolerance=2.0)
                reserve.walk_to(205, 0, tolerance=2.0)
            reserve.walk_to(6, -6, tolerance=2.0)

        actions: list[Callable[[], object]] = [
            place_carrier,
            place_visitor,
            place_opponent,
            partial(keep_squad_in_play, players[5], True),
            partial(keep_squad_in_play, players[3], False),
            partial(empty.walk_to, 189, -3, 1.2),
        ]
        if os.environ.get("RIDGE_EXPORT_LINUX") == "1":

            def capture_preview() -> None:
                """Keep the outcome of the optional art capture independent of both demo routes."""
                try:
                    record_village(
                        players[2], PROJECT / "build/Dinner-at-the-Ridge-Preview.mp4"
                    )
                except (RuntimeError, OSError, subprocess.SubprocessError) as error:
                    print(f"Village preview incomplete: {error}", flush=True)

            actions.append(capture_preview)
        together(*actions)
        empty.screenshot(PROJECT / "Demos/Diagnostics/squad-with-equipment.png")
        if carrier_stop is None or opposing_stop is None:
            raise RuntimeError("The encounter did not reach the road.")
        bx, by, _ = carrier_stop
        ox, oy, _ = opposing_stop
        opponent = players[6]
        opponent.face_heading(math.degrees(math.atan2(by - oy, bx - ox)))
        opponent.input("key", "v")
        opponent.input("key", "b")
        for _ in range(6):
            opponent.input("mousedown", "1", "sleep", ".31", "mouseup", "1")
            time.sleep(0.36)
            if any(
                "ELIMINATED" in row.text.upper()
                for row in carrier.lines(region=ELIMINATION)
            ):
                break
        carrier.find(r"^ELIMINATED$", timeout=5, region=ELIMINATION)
        carrier.screenshot(PROJECT / "Demos/Diagnostics/carrier-after-encounter.png")
        mark("The road encounter leaves a loot bag")
        together(
            partial(open_body, empty, bx, by, -1), partial(open_body, full, bx, by, 1)
        )
        mark("Two players open the bag")
        click_last(empty, full)
        mark("Compare the two reserves")
        full.find(r"^AK-47\s+loaded", click=True, region=BAG_ITEMS)
        full.find(r"Replace 1", click=True, region=BAG_ITEMS)
        mark("The displaced weapon is available")
        empty.find(r"^SCAR\s+loaded", timeout=5, region=BAG_ITEMS)
        time.sleep(1)
        empty.find(r"^SCAR\s+loaded", click=True, region=BAG_ITEMS)
        full.input("keydown", "w", "sleep", "1.5", "keyup", "w")
        if any(
            re.search(r"Body\s*inventory", row.text, re.IGNORECASE)
            for row in full.lines(region=BAG_TITLE)
        ):
            raise RuntimeError("The bag remained open when this player walked away")
        mark("Leaving the bag")
        # Re-enter the public two-metre radius. The earlier exact approach points
        # leave room for two visitors. One visitor returning can walk straight to the bag.
        open_body(full, bx, by, 1)
        mark("Returning to the bag")
        full.find(r"^M16\s+loaded", region=BAG_ITEMS)
        # Leave a reserve stack as well, so the last pickup needs no further weapon swap.
        full.find(r"^5[.,]?\s*56\s*mm\s*[xX]", click=True, region=BAG_ITEMS)
        time.sleep(1)
        for player in (empty, full):
            player.find(r"^Close$", click=True, region=CLOSE_BAG)
            player.input("key", "Tab")
            player.find(r"^Inventory$", region=BAG_TITLE)
        time.sleep(2)


def dinner_route(players: list[Player], dest: Path) -> None:
    """Record the tower crossing, the waiting teammate's result, the meal and a clean new round.

    Args:
        players: The two complete squads in a newly hosted room.
        dest: Paired recording destination, published after the reset is observed.
    """
    survivor, teammate = players[:2]
    with record_pair(survivor, teammate, dest) as mark:
        started = start_round(players)
        together(
            partial(survivor.walk_to, 275, 0),
            *(partial(players[i].walk_to, 335, (i - 2) * 1.8) for i in (1, 2, 3)),
        )
        # All eyes initially face east. The water tower at X320 crosses the first
        # moving blue edge while this spot on the road remains inside the white circle.
        time.sleep(max(0, started + 62 - time.monotonic()))
        mark("The wall at the east road")
        # One person watches the building throughout the crossing. The other
        # keeps the map open, so both views record the same moving edge.
        teammate.input("key", "m")
        teammate.find(r"Close map", region=(330, 644, 180, 39))
        mark("Map during contraction")
        time.sleep(max(0, started + 80 - time.monotonic()))
        mark("The water tower at the edge")
        time.sleep(max(0, started + 90 - time.monotonic()))
        teammate.input("key", "m")
        mark("The wall has passed the tower")

        def wait_in_lobby() -> None:
            """Keep the eliminated teammate connected and observing the result."""
            teammate.find(r"^ELIMINATED$", timeout=135, region=ELIMINATION)
            teammate.find(r"Return to lobby", click=True, region=ELIMINATION)
            teammate.find(r"Waiting in the lobby", region=ELIMINATION)
            mark("Eliminated teammate waits")

        together(partial(survivor.walk_to, 6, -6), wait_in_lobby)
        for player in (survivor, teammate):
            player.find(
                r"Winner Winner Chicken Dinner", timeout=155, region=(43, 17, 621, 73)
            )
            player.find(r"Squad 01", timeout=4, region=(43, 82, 345, 48))
        mark("Winning squad at dinner")
        time.sleep(1)
        survivor.screenshot(PROJECT / "Demos/Diagnostics/winning-squad.png")
        teammate.screenshot(PROJECT / "Demos/Diagnostics/winner-from-lobby.png")
        time.sleep(8)
        survivor.find(r"Return to lobby", click=True, region=REMATCH_LABEL)
        for player in players:
            player.find(r"SQUAD ROOM", timeout=14, region=ROOM_TITLE)
        start_round(players)
        for player in (survivor, teammate):
            player.input("key", "Tab")
            player.find(r"^Inventory$", region=BAG_TITLE)
            player.find(r"1\s+Empty", region=CARRIED)
            player.find(r"2\s+Empty", region=CARRIED)
            player.find(r"^Rockets\s+0$", region=CARRIED)
        mark("Empty inventory in the new round")
        time.sleep(2)


def main() -> None:
    """Record two complete native routes and retain only completed, readable paired media."""
    dest = PROJECT / "Demos"
    dest.mkdir(exist_ok=True)
    failures: list[str] = []
    for name, route in (
        ("east-road-bag", bag_route),
        ("water-tower-dinner", dinner_route),
    ):
        try:
            with tempfile.TemporaryDirectory(prefix="ridge-playthrough-") as temp:
                with native_players(PROJECT, Path(temp)) as players:
                    seat_room(players)
                    route(players, Path(temp) / f"{name}.mkv")
                movie = Path(temp) / f"{name}.mkv"
                probe = subprocess.check_output(
                    [
                        "ffprobe",
                        "-v",
                        "error",
                        "-select_streams",
                        "v",
                        "-show_entries",
                        "stream=index",
                        "-of",
                        "csv=p=0",
                        str(movie),
                    ],
                    text=True,
                )
                if len(probe.splitlines()) != 2:
                    raise RuntimeError(
                        "The delivery recording must contain both captured screens"
                    )

                shutil.copyfile(movie, dest / f"{name}.mkv.partial")
                (dest / f"{name}.mkv.partial").replace(dest / f"{name}.mkv")
        except (RuntimeError, TimeoutError, subprocess.SubprocessError) as error:
            failures.append(f"{name}: {error}")
            print(f"Could not finish {name}: {error}", flush=True)
    if failures:
        raise RuntimeError("\n".join(failures))


if __name__ == "__main__":
    main()
