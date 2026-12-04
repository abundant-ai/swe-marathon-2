"""Private native-client controller. Its only network interface is the room loopback."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import pwd
import re
import secrets
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import asdict
from pathlib import Path
from threading import Barrier

sys.path.insert(0, str(Path(__file__).resolve().parent))

from verifier.application.action_capture import record_action
from verifier.application.desktop import GAME_KEYS, input_event
from verifier.application.media import audio_windows, record_frame
from verifier.application.observer import measurement
from verifier.application.room import (
    Client,
    NativeRuntimeUnavailable,
    child_sockets,
    play_client,
    save_event,
)
from verifier.application.sound import monitor
from verifier.application.transport import loopback_only
from verifier.application.zone_watch import ZoneWatch, start_watch

# Ordinary readable names make the independent roster legible in small native HUDs.
PLAYER_NAMES = [
    "Amber",
    "Aspen",
    "Badger",
    "Basil",
    "Beech",
    "Birch",
    "Cedar",
    "Cherry",
    "Clover",
    "Comet",
    "Crane",
    "Dawn",
    "Delta",
    "Dune",
    "Ember",
    "Fern",
    "Finch",
    "Flint",
    "Fox",
    "Frost",
    "Gale",
    "Garnet",
    "Hazel",
    "Heron",
    "Jade",
    "Juniper",
    "Kestrel",
    "Lark",
    "Laurel",
    "Lynx",
    "Maple",
    "Meadow",
    "Mint",
    "Moss",
    "Nova",
    "Oak",
    "Olive",
    "Onyx",
    "Otter",
    "Pearl",
    "Pine",
    "Plum",
    "Quartz",
    "Raven",
    "Reed",
    "Robin",
    "Rowan",
    "Sable",
    "Sage",
    "Spruce",
    "Stone",
    "Swift",
    "Teal",
    "Thorn",
    "Vale",
    "Willow",
    "Wren",
]


def perform(
    clients: dict[int, Client],
    stacks: dict[int, ExitStack],
    recordings: dict[int, tuple[ExitStack, Path]],
    watches: list[ZoneWatch],
    project: Path,
    profiles: Path,
    root: Path,
    start: int,
    sequence: int,
    request: dict[str, object],
    observe_engine: bool = False,
    ordinary_guests: Path | None = None,
) -> dict[str, object]:
    """Apply one typed supervisor request and journal its observable result.

    Args:
        clients: Actual game launches owned by this instance.
        stacks: Resource owners for each seat, including any disconnected one.
        recordings: Independently started microphone monitors belonging to live seats.
        watches: Real-time supervisor monitoring for the current round.
        project: Read-only packaged game.
        profiles: Room-private parent holding persistent per-seat homes across reconnects.
        root: Trusted output directory for captures.
        start: Monotonic nanosecond origin shared by every observer.
        sequence: Increasing evidence identifier assigned by this worker.
        request: Operation from the verifier over a private anonymous pipe.
        observe_engine: Mount the advisory probe only for the selected measurement build.
        ordinary_guests: Clean build for remote players who witness a host-side measurement.

    Returns:
        Supervisor data, never a grade or candidate-supplied event.
    """
    slot, op = request["slot"], request["op"]
    if type(slot) is not int or not 0 <= slot <= 40:
        raise ValueError("Invalid seat")
    event: dict[str, object] = {
        "sequence": sequence,
        "slot": slot,
        "op": op,
        "ms": (time.monotonic_ns() - start) // 1_000_000,
    }
    if op == "launch":
        if slot in clients:
            raise ValueError("Seat already has a process")
        stack = ExitStack()
        try:
            profile = profiles / f"player-{slot}"
            name_file = profiles / f"name-{slot}"
            if not profile.exists():
                profile.mkdir(mode=0o700)
                user = pwd.getpwnam("pubgplay")
                os.chown(profile, user.pw_uid, user.pw_gid)
                used = {record.read_text() for record in profiles.glob("name-*")}
                available = [name for name in PLAYER_NAMES if name not in used]
                name_file.write_text(secrets.choice(available))
            clean_guest = slot > 0 and ordinary_guests is not None
            client = stack.enter_context(
                play_client(
                    ordinary_guests if clean_guest else project,
                    root,
                    slot,
                    profile,
                    name_file.read_text(),
                    observe_engine=observe_engine and not clean_guest,
                )
            )
        except BaseException:
            stack.close()
            raise
        stacks[slot], clients[slot] = stack, client
        event.update(
            name=client.name,
            launch_id=client.launch_id,
            pid=client.process.pid,
            observed_build=client.observed_build,
        )
    else:
        client = clients[slot]
        alive = client.process.poll() is None
        event.update(name=client.name, launch_id=client.launch_id, running=alive)
        if op == "frame":
            frame = record_frame(client.display, root, start, f"seat{slot}-{sequence}")
            event.update(asdict(frame))
            event["engine"] = measurement(client.probe_dir)
        elif op == "audio-on":
            if slot in recordings:
                raise ValueError("Seat already has an active recording")
            take = stacks[slot].enter_context(ExitStack())
            path = root / f"seat{slot}-audio-{sequence}.wav"
            take.enter_context(monitor(client.audio_socket, path))
            recordings[slot] = (take, path)
            event["relative_path"] = path.name
        elif op == "audio-off":
            take, path = recordings.pop(slot)
            take.close()
            levels = audio_windows(path)
            with path.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            event.update(
                relative_path=path.name,
                sha256=digest,
                window_ms=25,
                windows=len(levels),
                peak_rms=max(levels),
            )
        elif op == "sample":
            event["engine"] = measurement(client.probe_dir)
        elif op == "zone-watch":
            other = request["other"]
            if watches or other == slot or other not in clients:
                raise ValueError("Zone observation needs two distinct admitted clients")
            watch = start_watch(root, (client, clients[other]))
            watches.append(watch)
            stacks[slot].callback(watch.close)
        elif op == "zone-status":
            if not watches:
                raise ValueError("No active zone observation")
            event.update(
                done=not watches[0].thread.is_alive(), errors=list(watches[0].failures)
            )
        elif op == "endpoints":
            event["sockets"] = [asdict(sock) for sock in child_sockets(client)]
        elif op == "burst":
            action = request["action"]
            watching = request["watching"]
            if (
                not isinstance(action, dict)
                or action.get("op") not in {"key", "hold", "click", "look"}
                or not isinstance(watching, list)
                or not 1 <= len(watching) <= 3
                or len(set(watching)) != len(watching)
                or any(index not in clients for index in watching)
            ):
                raise ValueError("Invalid native action recording request")
            verified = input_arguments(client, action)
            hold_ms = (
                action.get("ms", 100)
                if action["op"] == "hold" or "mousedown" in verified
                else 0
            )
            held_view = request.get("held_view") is True
            if held_view and hold_ms < 500:
                raise ValueError("A mid-hold capture needs a sustained input")
            event.update(
                record_action(
                    client,
                    [(i, clients[i]) for i in watching],
                    verified,
                    root,
                    start,
                    sequence,
                    request.get("audio") is True,
                    hold_ms=hold_ms,
                    held_view=held_view,
                )
            )
        elif op == "paired":
            inputs = request["inputs"]
            if (
                not isinstance(inputs, list)
                or len(inputs) != 2
                or inputs[0]["slot"] != slot
                or inputs[1]["slot"] == slot
            ):
                raise ValueError("Concurrent inputs require two different live seats")
            barrier = Barrier(2)

            def deliver(item: dict) -> dict:
                """Deliver a validated ordinary input when both seats are ready.

                Args:
                    item: Supervisor-owned outgoing control for one live launch.

                Returns:
                    Actual start time and input sent to this display.
                """
                seat = clients[item["slot"]]
                if (
                    item["op"] not in {"key", "click", "hold"}
                    or seat.process.poll() is not None
                ):
                    raise ValueError("Expected a live ordinary input")
                argv = input_arguments(seat, item)
                barrier.wait(timeout=3)
                at = time.monotonic_ns() - start
                input_event(seat.display, argv)
                return {"slot": item["slot"], "ns": at, "input": list(argv)}

            with ThreadPoolExecutor(max_workers=2) as workers:
                event["paired_inputs"] = list(workers.map(deliver, inputs))
            event["delivered"] = True
        elif op == "close":
            stacks.pop(slot).close()
            recordings.pop(slot, None)
            del clients[slot]
        elif op == "wait":
            seconds = request["seconds"]
            if type(seconds) is not int or not 1 <= seconds <= 30:
                raise ValueError(
                    "Game-clock observation must last between 1 and 30 real seconds"
                )
            start_wait = time.monotonic_ns()
            time.sleep(seconds)
            event.update(
                waited_ms=(time.monotonic_ns() - start_wait) // 1_000_000,
                delivered=alive,
            )
        elif op in ("key", "hold", "click", "look", "type"):
            if not alive:
                event["delivered"] = False
            else:
                args = input_arguments(client, request)
                if slot == 40 and (
                    op == "click" or (op == "key" and request["key"] == "Return")
                ):
                    with ThreadPoolExecutor(max_workers=1) as pool:
                        sampling = pool.submit(transient_endpoints, client)
                        input_event(client.display, args)
                        event["joining_sockets"] = sampling.result(timeout=5)
                else:
                    input_event(client.display, args)
                event.update(input=list(args), delivered=True)
        else:
            raise ValueError("Unknown room request")
    if (
        watches
        and op in {"click", "key"}
        and event.get("delivered")
        and slot == max(clients)
    ):
        watches[0].last_ready_ns[:] = [start + int(event["ms"]) * 1_000_000]
    save_event(root, event)
    return event


def transient_endpoints(client: Client) -> list[dict]:
    """Collect sockets held by the overflow process while it attempts to join.

    Args:
        client: The known forty-first process with its own authenticated UI.

    Returns:
        Unique kernel socket identities seen during an ordinary join attempt.
    """
    seen = {}
    until = time.monotonic() + 1.25
    while time.monotonic() < until:
        for socket in child_sockets(client):
            seen[socket.inode] = asdict(socket)
        time.sleep(0.015)
    return list(seen.values())


def input_arguments(client: Client, request: dict[str, object]) -> tuple[str, ...]:
    """Translate the supervisor's bounded human input vocabulary into X events.

    Args:
        client: Screen whose pixel bounds and key state constrain the event.
        request: One typed operation with no shell or program execution fields.

    Returns:
        Literal xdotool arguments for this player's display.
    """
    op = request["op"]
    if op in ("key", "hold"):
        key = request["key"]
        if not isinstance(key, str) or key not in GAME_KEYS:
            raise ValueError("Unknown game key")
        if op == "key":
            return ("key", key)
        ms = request["ms"]
        if type(ms) is not int or not 1 <= ms <= 5000:
            raise ValueError("Invalid key duration")
        modifier, tap = request.get("modifier"), request.get("tap_during_hold")
        if modifier is not None and (
            modifier not in ("Shift_L", "Control_L") or modifier == key
        ):
            raise ValueError("Invalid movement modifier")
        if tap is None:
            holding = ("sleep", str(ms / 1000))
        else:
            if (
                not isinstance(tap, str)
                or tap not in GAME_KEYS
                or tap in (key, modifier)
                or ms < 400
            ):
                raise ValueError(
                    "A moving key press needs a different game key and enough time"
                )
            holding = (
                "sleep",
                str(ms / 2000),
                "keydown",
                tap,
                "sleep",
                "0.12",
                "keyup",
                tap,
                "sleep",
                str((ms / 2 - 120) / 1000),
            )
        press = ("keydown", modifier) if modifier else ()
        release = ("keyup", modifier) if modifier else ()
        return (*press, "keydown", key, *holding, "keyup", key, *release)
    if op == "type":
        value = request["text"]
        if not isinstance(value, str) or not re.fullmatch(
            r"[a-zA-Z0-9. :_-]{1,48}", value
        ):
            raise ValueError("Invalid address or nickname")
        return ("type", "--clearmodifiers", "--", value)
    x, y = request["x"], request["y"]
    if type(x) is not int or type(y) is not int:
        raise ValueError("Expected integer pixel coordinates")
    if op == "look" and -1000 <= x <= 1000 and -1000 <= y <= 1000:
        return ("mousemove_relative", "--", str(x), str(y))
    button = request.get("button", 1)
    if (
        op == "click"
        and type(button) is int
        and button in (1, 3, 4, 5)
        and 0 <= x < client.display.width
        and 0 <= y < client.display.height
    ):
        if button in (1, 3):
            duration = request.get("ms", 100)
            if type(duration) is not int or not 1 <= duration <= 5000:
                raise ValueError("Invalid mouse-button duration")
            if button == 3 or duration > 100:
                return (
                    "mousemove",
                    str(x),
                    str(y),
                    "mousedown",
                    str(button),
                    "sleep",
                    str(duration / 1000),
                    "mouseup",
                    str(button),
                )
        return ("mousemove", str(x), str(y), "click", str(button))
    raise ValueError("Invalid mouse event")


def main() -> None:
    """Initialize the private LAN and serve one isolated evaluation until its parent closes the pipe."""
    project, root = map(Path, sys.argv[1:3])
    parent_network = sys.argv[3]
    options = argparse.ArgumentParser()
    options.add_argument("--observe-engine", action="store_true")
    options.add_argument("--ordinary-guests", type=Path)
    packages = options.parse_args(sys.argv[4:])
    if packages.ordinary_guests is not None and not packages.ordinary_guests.is_dir():
        raise ValueError("Ordinary guest build is unavailable")
    if not project.is_dir() or not root.is_dir():
        raise ValueError("Expected trusted build and capture directories")
    if os.readlink("/proc/self/ns/net") == parent_network or not loopback_only():
        raise RuntimeError("Room worker requires a new private network namespace")
    subprocess.run(["ip", "link", "set", "lo", "up"], check=True)
    clients: dict[int, Client] = {}
    stacks: dict[int, ExitStack] = {}
    recordings: dict[int, tuple[ExitStack, Path]] = {}
    watches: list[ZoneWatch] = []
    profile_home = tempfile.TemporaryDirectory(dir="/var/tmp", prefix="squad-homes-")
    profiles = Path(profile_home.name)
    profiles.chmod(0o711)
    start = time.monotonic_ns()
    print(json.dumps({"ready": True}), flush=True)
    try:
        for index, line in enumerate(sys.stdin, 1):
            record = perform(
                clients,
                stacks,
                recordings,
                watches,
                project,
                profiles,
                root,
                start,
                index,
                json.loads(line),
                observe_engine=packages.observe_engine,
                ordinary_guests=packages.ordinary_guests,
            )
            print(json.dumps(record), flush=True)
    except NativeRuntimeUnavailable as error:
        print(json.dumps({"native_runtime_unavailable": str(error)}), flush=True)
    finally:
        for stack in reversed(tuple(stacks.values())):
            stack.close()
        profile_home.cleanup()


if __name__ == "__main__":
    main()
