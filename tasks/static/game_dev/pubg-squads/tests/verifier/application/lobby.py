"""Assemble opposing squads and record a full-room attempt through real clients."""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from pathlib import Path

from pydantic_ai import Agent
from verifier.application.controller import Room
from verifier.application.desktop import visible_text
from verifier.application.gameplay_failure import IncompleteInteraction
from verifier.application.media import Capture
from verifier.application.navigation import Screen, locate, sample, wait_control
from verifier.application.review import exercise
from verifier.application.zone_watch import opening_hud
from verifier.checks.test_match import ClientConnection, RosterView, check_capacity
from verifier.judging.pilot import Plan
from verifier.judging.roster import read_admission, read_roster
from verifier.judging.visual import VisualDecision, judge_visual, visual_agent
from verifier.scoring import CheckResult

HOST = re.compile(
    r"(?:host(?: a| new)?(?: room| game| match| server)?|create (?:room|game|lobby))",
    re.IGNORECASE,
)
JOIN = re.compile(
    r"join(?: a)?(?: room| game| match| server| by address)?|connect", re.IGNORECASE
)
READY = re.compile(r"ready(?: up)?|i.?m ready", re.IGNORECASE)
CANCEL = re.compile(
    r"(?:cancel ready|unready|not ready|cancel countdown)", re.IGNORECASE
)
OVERFLOW = re.compile(
    r"room.{0,25}full|server.{0,25}full|capacity.{0,20}reached|lobby.{0,20}full",
    re.IGNORECASE,
)


class AdmissionRefused(Exception):
    """A real client saw a capacity refusal with existing members holding their seats."""

    def __init__(self, participants: int, screen: Screen) -> None:
        """Store the last successful count and the overflow client's private capture.

        Args:
            participants: Number of earlier native clients admitted to this room.
            screen: Actual visual refusal on the next native client.
        """
        super().__init__(f"Room-full message on attempted player {participants + 1}")
        self.participants = participants
        self.screen = screen


@dataclass(frozen=True)
class Lobby:
    """Network and screen evidence collected as each human-controlled seat joins."""

    snapshots: tuple[Screen, ...]
    endpoints: dict[int, tuple[dict, ...]]
    admitted: int
    room_port: int | None
    game_names: tuple[str, ...] = ()


def navigate(
    room: Room,
    pilot: Agent[None, Plan],
    slot: int,
    labels: re.Pattern[str],
    intent: str,
    *,
    timeout: float = 5,
) -> Screen:
    """Use visible control text when clear and normal visual navigation otherwise.

    Args:
        room: Fresh LAN session.
        pilot: Input-only fallback for a differently arranged UI.
        slot: Real player whose keyboard and pointer receive the action.
        labels: Common user-visible wording.
        intent: Specific goal for a layout which OCR cannot navigate.
        timeout: Seconds for a control to appear before using the visual fallback.

    Returns:
        Private capture from the affected player's screen.
    """
    captured = wait_control(room, slot, labels, timeout, click=True)
    if captured is not None:
        return captured
    exercise(room, pilot, f"Operate seat {slot} only. {intent}", (slot,), turns=4)
    return sample(room, slot)


def type_room_address(room: Room, slot: int, screen: Screen, address: str) -> bool:
    """Replace a visible network address using the guest's own editable field.

    Args:
        room: Supervisor that owns the private desktop.
        slot: Guest whose normal pointer and keyboard receive the input.
        screen: A frame of the guest's active connection menu.
        address: Intended loopback host and port for this match.

    Returns:
        True when a single visible address was located and replaced.
    """
    pattern = re.compile(
        r"(?:localhost|(?:\d{1,3}[.,]){3}\d{1,3})\s*:\s*\d{1,5}", re.IGNORECASE
    )
    for lines in (screen.lines, visible_text(screen.file, enlarge=True)):
        fields = [row for row in lines if pattern.fullmatch(row.text.strip())]
        if len(fields) == 1:
            field = fields[0]
            room.send(
                slot,
                "click",
                x=(field.left + field.right) // 2,
                y=(field.top + field.bottom) // 2,
            )
            room.send(slot, "key", key="ctrl+a")
            room.send(slot, "type", text=address)
            return True
    return False


def join_address(
    room: Room, pilot: Agent[None, Plan], slot: int, port: int | None
) -> None:
    """Use the guest's actual address field before asking it to connect.

    Args:
        room: Isolated room containing the waiting guest and running host.
        pilot: Input driver for custom fields, menus and layouts.
        slot: Desktop that should join.
        port: Observed listening port, or the usual Unreal LAN port when unavailable.
    """
    address = f"127.0.0.1:{port or 7777}"
    # A new process often spends its first frames compiling shaders. Inspect the
    # address only after a real join control appears on this particular desktop.
    menu = wait_control(room, slot, JOIN, timeout=65)
    if menu is None:
        menu = sample(room, slot)
    displayed = re.sub(r"\s+", "", menu.words).casefold()
    addresses = (address, address.replace("127.0.0.1", "localhost"))
    if not any(value in displayed for value in addresses):
        text = "\n".join(line.text for line in visible_text(menu.file, enlarge=True))
        displayed = re.sub(r"\s+", "", text).casefold()
    if any(value in displayed for value in addresses):
        button = locate(menu, JOIN)
        if button is None:
            navigate(
                room, pilot, slot, JOIN, f"Join the room at {address}.", timeout=18
            )
        else:
            room.send(slot, "click", x=button[0], y=button[1])
        return
    if type_room_address(room, slot, menu, address):
        navigate(room, pilot, slot, JOIN, f"Join the room at {address}.", timeout=10)
        return
    exercise(
        room,
        pilot,
        f"Operate seat {slot}. Enter {address} in its connection field and join this room. If the menu discovers rooms instead, select the running host.",
        (slot,),
        turns=6,
    )


def host_port(room: Room, initial_ports: set[int]) -> int | None:
    """Wait for the visible host or its native game process to publish the room address.

    Args:
        room: LAN whose host has just chosen the normal room-creation control.
        initial_ports: Sockets observed on that process before the user clicked Host.

    Returns:
        The advertised or uniquely identifiable listen port, or None for room discovery.
    """
    # The listen socket may open several seconds after the Host button receives its press.
    deadline = time.monotonic() + 45
    port = None
    while time.monotonic() < deadline:
        host = sample(room, 0)
        open_ports = {s["port"] for s in room.send(0, "endpoints")["sockets"]}
        new_ports = open_ports - initial_ports
        address = re.search(
            r"(?:127\.0\.0\.1|localhost|0\.0\.0\.0):([0-9]{1,5})",
            host.words,
            re.IGNORECASE,
        )
        if address and int(address[1]) in open_ports:
            port = int(address[1])
        elif 7777 in open_ports:
            port = 7777
        elif len(new_ports) == 1:
            port = next(iter(new_ports))
        if port is not None:
            break
        # A dedicated server may be separate from the local front-end process.
        if address and any(READY.fullmatch(line.text.strip()) for line in host.lines):
            port = int(address[1])
            break
        time.sleep(0.25)

    return port


def prepare(room: Room, pilot: Agent[None, Plan], count: int) -> Lobby:
    """Host a room, join the other independent native processes, and seat complete squads.

    Args:
        room: New isolated LAN.
        pilot: Layout-independent player for unusual visible interfaces.
        count: Number of real participants to connect, excluding a capacity-test overflow attempt.

    Returns:
        Lobby snapshots and supervisor-attributed sockets sampled during admission.
    """
    if count != 2 and count not in range(8, 41, 4):
        raise ValueError(
            "Expected either two lobby clients or two to ten complete squads"
        )
    shots = []
    game_names: list[str] = []
    endpoints = {}
    room.send(0, "launch")
    initial_ports = {s["port"] for s in room.send(0, "endpoints")["sockets"]}
    navigate(
        room, pilot, 0, HOST, "Host a new LAN room from the main menu.", timeout=45
    )
    port = host_port(room, initial_ports)

    def seat_pattern(slot: int) -> re.Pattern[str]:
        """Return the public squad label for this human player's group of four.

        Args:
            slot: Native player index.

        Returns:
            Common numbered squad and team button wording.
        """
        return re.compile(
            rf"(?:join\s+)?(?:team|squad)\s*[#:-]?\s*0?{slot // 4 + 1}(?:\s*\(?[0-4]/4\)?)?",
            re.IGNORECASE,
        )

    for slot in range(count):
        if slot:
            room.send(slot, "launch")
            join_address(room, pilot, slot, port)
        if slot:
            admitted = wait_control(room, slot, READY, timeout=14)
            if admitted is None:
                first_view = sample(room, slot)
                notice = read_admission(
                    first_view.file, room.root / f"admission-{slot}.json"
                )
                if notice.state == "room_full":
                    raise AdmissionRefused(slot, first_view)
                if notice.state != "admitted":
                    # A front-end can discard a click during map travel. Re-read the
                    # visible field and retry from this same connected player process.
                    join_address(room, pilot, slot, port)
                    admitted = wait_control(room, slot, READY, timeout=18)
                    if admitted is None:
                        last_view = sample(room, slot)
                        retry = read_admission(
                            last_view.file, room.root / f"admission-retry-{slot}.json"
                        )
                        if retry.state == "room_full":
                            raise AdmissionRefused(slot, last_view)
                        if retry.state != "admitted":
                            raise IncompleteInteraction(
                                f"Guest {slot} never reached a visible squad lobby after joining"
                            )
        navigate(
            room,
            pilot,
            slot,
            seat_pattern(slot),
            (
                "Choose an empty squad for the next group of four. If the game has already "
                "placed you in a squad by yourself, keep that seat. Leave yourself unready."
                if slot % 4 == 0
                else f"Join the squad containing the {slot % 4} people from the current group of four. "
                "Earlier groups already have four seats. If you are already in the right squad, "
                "keep your seat. Leave yourself unready."
            ),
            timeout=8,
        )
        screen = sample(room, slot)
        shots.append(screen)
        if count == 40:
            suggested = re.sub(r"\s+", "", room.names[slot]).casefold()
            lines = screen.lines
            if not any(
                re.search(r"\b" + re.escape(suggested) + r"\b", row.text, re.IGNORECASE)
                for row in lines
            ):
                lines = visible_text(screen.file, enlarge=True)
            if any(
                re.search(r"\b" + re.escape(suggested) + r"\b", row.text, re.IGNORECASE)
                for row in lines
            ):
                game_names.append(suggested)
            else:
                names = set(read_roster(screen.file)).difference(game_names)
                if len(names) != 1:
                    all_seats = roster_pages(room, pilot, slot, screen, count=slot + 1)
                    names = set(all_seats).difference(game_names)
                if len(names) != 1:
                    raise IncompleteInteraction(
                        "Could not identify the player who just joined this lobby"
                    )
                game_names.append(names.pop())
        endpoints[slot] = tuple(room.send(slot, "endpoints")["sockets"])
    return Lobby(tuple(shots), endpoints, count, port, tuple(game_names))


def ready_room(
    room: Room, pilot: Agent[None, Plan], count: int, *, watch_zone: bool = False
) -> tuple[Screen, ...]:
    """Ready each independent client through its own visible controls and capture shared play.

    Args:
        room: Running LAN containing the complete squads.
        pilot: Input fallback for alternative menus.
        count: Number of real clients currently seated.
        watch_zone: Start the trusted clock observer just before the last player readies up.

    Returns:
        Views sampled after giving the normal countdown sufficient time to finish.
    """
    for slot in range(count):
        if watch_zone and slot == count - 1:
            room.send(0, "zone-watch", other=4)
        navigate(
            room,
            pilot,
            slot,
            READY,
            "Mark yourself ready once for this round.",
            timeout=2,
        )
    time.sleep(5.5)
    deadline = time.monotonic() + 55
    for attempt in range(18):
        pair = (sample(room, 0), sample(room, count - 1))
        if all(
            opening_hud(view.words)
            or opening_hud(
                "\n".join(row.text for row in visible_text(view.file, enlarge=True))
            )
            for view in pair
        ):
            break
        if attempt >= 3 and attempt % 4 == 3:
            verdict = judge_visual(
                visual_agent(),
                "Both desktops currently show the controllable in-round game, with "
                "their own player HUD. A waiting, loading or countdown screen on either desktop "
                "means at least one player is still waiting to enter the round.",
                tuple(native_capture(view) for view in pair),
                (),
                room.root / f"round-ready-{attempt}.json",
                evidence_type="state",
            )
            if verdict.outcome == "demonstrated":
                break
        if time.monotonic() >= deadline:
            raise IncompleteInteraction(
                "Two clients did not both show active play after the countdown"
            )
        time.sleep(1)
    else:
        raise IncompleteInteraction(
            "The match opening could not be confirmed on two desktops"
        )
    return tuple(sample(room, slot, read_labels=False) for slot in range(count))


def native_capture(screen: Screen) -> Capture:
    """Read original desktop pixels with the supervisor's acquisition time and seat.

    Args:
        screen: Immutable native frame captured in the room.

    Returns:
        A model input labelled with this seat's independent desktop identity.
    """
    return Capture(
        screen.frame.actor,
        screen.frame.elapsed_ns // 1_000_000,
        screen.file.read_bytes(),
    )


def admitted_names(lobby: Lobby, seats: dict[str, int | str]) -> tuple[str, ...]:
    """Match each real join to its screen name, including games that assign their own nicknames.

    Args:
        lobby: Screens taken in order after each individual player took a seat.
        seats: Shared final roster transcribed independently from two native screens.

    Returns:
        One observed display identity for each successive join.

    Raises:
        IncompleteInteraction: An intermediate view cannot identify the newly added seat.
    """
    if len(lobby.game_names) == len(lobby.snapshots) and set(lobby.game_names) == set(
        seats
    ):
        return lobby.game_names
    raise IncompleteInteraction(
        "The final visible roster disagreed with the names observed at admission"
    )


def roster_pages(
    room: Room, pilot: Agent[None, Plan], slot: int, screen: Screen, *, count: int = 40
) -> dict[str, int | str]:
    """Collect the complete roster from a single player's display, including scrollable lists.

    Args:
        room: Full lobby before anybody has readied up.
        pilot: Operator of the game's visible tabs, scrolling and navigation.
        slot: Observer whose view supports this roster.
        screen: Native lobby capture after the current player took a seat.
        count: Number of players connected when these pages were captured.

    Returns:
        The names and squads transcribed across consistent pages.

    Raises:
        IncompleteInteraction: A player changed squads during inspection or the last seats were unreadable.
    """
    entries = read_roster(screen.file)
    if len(entries) == count:
        return entries
    visited = {screen.frame.sha256}
    route = exercise(
        room,
        pilot,
        f"Use only seat {slot}'s lobby view. Find the {count} connected players and their squads. "
        "Scroll the list or open squad tabs to show every occupied roster page. Leave all "
        "players in their current seats and readiness states.",
        (slot,),
        turns=18,
    )
    for frame in route.views:
        if frame["actor"] != screen.frame.actor or frame["sha256"] in visited:
            continue
        visited.add(frame["sha256"])
        page = read_roster(room.root / frame["relative_path"])
        if any(
            name in entries and entries[name] != squad for name, squad in page.items()
        ):
            raise IncompleteInteraction(
                "A player appeared in different squads across the roster views"
            )
        entries.update(page)
        if len(entries) == count:
            return entries
    raise IncompleteInteraction(
        f"The native roster pages did not show {count} distinct occupied seats"
    )


def full_room(
    room: Room,
    pilot: Agent[None, Plan],
    judge: Agent[None, VisualDecision],
    output: Path,
) -> CheckResult:
    """Count forty playing native clients and test refusal of a separate forty-first launch.

    Args:
        room: Fresh private room with no processes launched yet.
        pilot: Normal human-input planner for differing lobby layouts.
        judge: Independent reviewer of the attempted join and each player’s live controls.
        output: Trusted output directory.

    Returns:
        A capacity observation backed by separate process, transport and original desktop records.
        Transcription or acquisition uncertainty remains distinct from a confirmed cap.
    """
    lobby = prepare(room, pilot, 40)
    room.send(40, "launch")
    join_address(room, pilot, 40, lobby.room_port)
    overflow = sample(room, 40)
    notice_screens = [overflow]
    overflow_socket = room.send(40, "endpoints")
    deadline = time.monotonic() + 15
    while not OVERFLOW.search(overflow.words) and time.monotonic() < deadline:
        overflow = sample(room, 40)
        if overflow.words.strip() and overflow.words != notice_screens[-1].words:
            notice_screens.append(overflow)
        time.sleep(0.12)
    host, guest = sample(room, 0), sample(room, 39)
    observed = tuple(
        roster_pages(room, pilot, slot, screen)
        for slot, screen in ((0, host), (39, guest))
    )
    views = ready_room(room, pilot, 40)
    turned = []
    for slot in range(len(views)):
        room.send(slot, "look", x=160 if slot % 2 == 0 else -160, y=0)
        time.sleep(0.25)
        turned.append(sample(room, slot, read_labels=False))
    notice = None
    notice_path = output / "capacity-notice.json"
    for index, candidate in enumerate(reversed(notice_screens)):
        notice_path = output / f"capacity-notice-{index}.json"
        notice = read_admission(candidate.file, notice_path)
        if notice.state != "unclear":
            overflow = candidate
            break
    assert notice is not None
    snapshots = [
        {"before": before.frame.relative_path, "after": after.frame.relative_path}
        for before, after in zip(views, turned, strict=True)
    ]
    evidence = output / "capacity.json"
    evidence.write_text(
        json.dumps(
            {
                "admissions": snapshots,
                "overflow": overflow.frame.relative_path,
                "sockets": lobby.endpoints,
                "overflow_endpoints": overflow_socket,
                "visible_squads": observed,
                "host_view": host.frame.relative_path,
                "guest_view": guest.frame.relative_path,
            },
            indent=2,
        )
    )
    if notice.state in {"admitted", "squad_only"}:
        return CheckResult(
            "room.capacity",
            "failed",
            "The extra guest could enter the room or choose another squad. "
            + notice.message,
            (evidence.name, notice_path.name),
        )
    if notice.state != "room_full":
        raise IncompleteInteraction(
            "Full-room refusal or its reason was unclear in the recorded notices"
        )
    if not observed[0] or observed[0] != observed[1]:
        raise IncompleteInteraction(
            "The roster views did not yield a reliable common transcription"
        )
    names = admitted_names(lobby, observed[0])
    for start in range(0, len(views), 4):
        shots = tuple(
            native_capture(view)
            for i in range(start, start + 4)
            for view in (views[i], turned[i])
        )
        path = output / f"capacity-playing-{start // 4 + 1}.json"
        playing = judge_visual(
            judge,
            "Each of these four named desktops is in the playable 3D round. Compare each player's "
            "two world views. That player's viewpoint turns after their own mouse input. The HUD "
            "and character should still belong to their round. A lobby, spectator or fixed camera "
            "is insufficient evidence of player control. Report which seats respond and any that do not.",
            shots,
            tuple(
                f"Camera turn delivered to {view.frame.actor}"
                for view in views[start : start + 4]
            ),
            path,
        )
        if playing.outcome == "contradicted":
            return CheckResult(
                "room.capacity",
                "failed",
                playing.explanation,
                (evidence.name, path.name),
            )
        if playing.outcome != "demonstrated":
            raise IncompleteInteraction(
                "Active play was unclear on one or more native desktops; see "
                + path.name
            )
    room_id = room.root.name

    def identity(slot: int) -> str:
        """Identify a known client transport from the supervisor's attributed UDP endpoint.

        Args:
            slot: A launched room participant.

        Returns:
            Unique namespace, port and socket inode, including the listen host.
        """
        sockets = lobby.endpoints[slot] if slot < 40 else overflow_socket["sockets"]
        if slot == 0 and lobby.room_port:
            sockets = tuple(s for s in sockets if s["port"] == lobby.room_port)
        if not sockets:
            return ""
        return "|".join(
            sorted(f"{s['namespace']}/{s['port']}/{s['inode']}" for s in sockets)
        )

    participants = []
    for i in range(len(views)):
        name = names[i]
        participants.append(
            ClientConnection(
                name, room.last[i]["launch_id"], identity(i), room_id, "playing"
            )
        )
    # A refused UDP connection may be torn down before its error overlay is drawn. The
    # supervisor also samples its socket during the actual Join input to retain that short-lived endpoint.
    extra_identity = identity(40) or room.refused_socket(40)
    if not extra_identity:
        raise RuntimeError(
            "Could not attribute the refused connection to the overflow launch"
        )
    failed = ClientConnection(
        room.names[40], room.last[40]["launch_id"], extra_identity, room_id, "room-full"
    )
    rosters = tuple(
        RosterView(participants[i].name, view)
        for i, view in zip((0, 39), observed, strict=True)
    )
    ok = check_capacity(tuple(participants), failed, rosters)
    return CheckResult(
        "room.capacity",
        "passed" if ok else "failed",
        "Compared forty separate live clients, two roster views and the additional join attempt.",
        (evidence.name,),
    )
