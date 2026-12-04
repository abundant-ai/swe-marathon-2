"""Check the launch manual against its actual text and the real packaged client session."""

from __future__ import annotations

import json
import re
from pathlib import Path

from pydantic_ai import Agent
from verifier.application.controller import Room
from verifier.application.desktop import visible_text
from verifier.application.lobby import HOST, JOIN, READY, join_address
from verifier.application.navigation import wait_control
from verifier.application.review import Evidence, exercise, review_evidence
from verifier.context import VerificationContext
from verifier.judging.manual import read_manual
from verifier.judging.manual_map import verify_manual_map
from verifier.judging.pilot import Plan
from verifier.judging.roster import read_roster
from verifier.scoring import CheckResult

ENGINE_VERSION = re.compile(
    r"(?<![\w.])(?:UE\s*[-v]?\s*)?(\d+\.\d+(?:\.\d+)?)(?!\w|\.\d)", re.IGNORECASE
)


def play_manual(room: Room, pilot: Agent[None, Plan], guide: str) -> Evidence:
    """Follow the public joining directions, then have the guest change squads.

    Args:
        room: Independent host and guest with separate input and screen capture.
        pilot: Native UI operator. The visual reviewer assesses the result separately.
        guide: Host, join, and local multiplayer excerpts from the submitted manual.

    Returns:
        Inputs and before-and-after views of the two clients for both steps.
    """
    for slot in (0, 1):
        room.send(slot, "launch")
    host_menu = wait_control(room, 0, HOST, timeout=40)
    menu_views = tuple(room.send(i, "frame") for i in (0, 1))
    direct_host = re.search(
        r"\b(?:choose|click|select|press)\s+(?:the\s+)?[*`’‘'\"]*(host(?: a| new)?(?: room| game| match| server)?)\b",
        guide,
        re.IGNORECASE,
    )
    if not (
        direct_host
        and host_menu
        and wait_control(
            room,
            0,
            re.compile(re.escape(direct_host[1]), re.IGNORECASE),
            timeout=2,
            click=True,
        )
    ):
        exercise(
            room,
            pilot,
            "Host the room as client 0 using the documented controls and wait for its roster.",
            (0,),
            turns=12,
            player_guide=guide,
            input_slots=(0,),
        )
    room_views = tuple(room.send(i, "frame") for i in (0, 1))
    local_address = re.search(
        r"\b(?:localhost|127\.0\.0\.1):(\d{1,5})\b", guide, re.IGNORECASE
    )
    if local_address and wait_control(room, 1, JOIN, timeout=12):
        join_address(room, pilot, 1, int(local_address[1]))
    else:
        exercise(
            room,
            pilot,
            "Join the host as client 1 by following the supplied local connection directions. Wait for the roster.",
            (1,),
            turns=12,
            player_guide=guide,
            input_slots=(1,),
        )
    wait_control(room, 1, READY, timeout=12)
    before = tuple(room.send(i, "frame") for i in (0, 1))
    guest_screen = room.root / before[1]["relative_path"]
    guest_name = re.sub(r"\s+", "", room.names[1]).casefold()
    previous = read_roster(guest_screen).get(guest_name)
    if isinstance(previous, int):
        # Named squads can be buttons or static headings. The two subsequent
        # screens show whether activating a different visible group actually worked.
        for label in visible_text(guest_screen, enlarge=True):
            group = re.fullmatch(
                r"(?:team|squad)\s*[#:]?\s*(\d{1,2})", label.text.strip(), re.IGNORECASE
            )
            if group and int(group[1]) - 1 != previous:
                room.send(
                    1,
                    "click",
                    x=(label.left + label.right) // 2,
                    y=(label.top + label.bottom) // 2,
                )
                break
    after = tuple(room.send(i, "frame") for i in (0, 1))
    teams = [
        read_roster(room.root / view["relative_path"]).get(guest_name) for view in after
    ]
    move = Evidence((), (), "observed", "")
    if (
        previous is None
        or teams[0] is None
        or teams[0] == previous
        or teams[0] != teams[1]
    ):
        move = exercise(
            room,
            pilot,
            "Keep the host on its original seat. On client 1, choose another squad with an open seat. "
            "Watch both rosters until the guest's name appears in the new squad on each screen.",
            (0, 1),
            turns=15,
            player_guide=guide,
            input_slots=(1,),
        )
    inputs = tuple(
        {
            k: event[k]
            for k in ("slot", "sequence", "ms", "input", "delivered")
            if k in event
        }
        for line in (room.root / "events.jsonl").read_text().splitlines()
        if (event := json.loads(line)).get("delivered")
    )
    return Evidence(
        menu_views + room_views + before + after + move.views,
        inputs,
        move.status,
        move.reason,
    )


def test_manual(context: VerificationContext) -> CheckResult:
    """Require supported documentation and an actual launch with two independent native clients.

    Args:
        context: Documentation, native room, and the private audit destination.

    Returns:
        The combined documentation and operational verdict, with source excerpts.
    """
    play = context.live
    if not play.delivery.readme.strip():
        return CheckResult(play.check, "failed", "The project README is missing.")
    excerpts = read_manual(play.delivery.readme)
    locations = {
        field: play.delivery.readme_file
        for field, excerpt in excerpts.items()
        if excerpt
    }
    # The brief accepts the balance notes and full-room directions in supporting documents.
    missing_notes = [field for field in ("balance", "full_room") if not excerpts[field]]
    if missing_notes:
        documents = sorted(
            (
                path
                for path in play.delivery.source.rglob("*")
                if path.suffix.casefold() in {".md", ".txt", ".rst"}
                and path.relative_to(play.delivery.source).as_posix().casefold()
                != play.delivery.readme_file.casefold()
                and not path.is_symlink()
                and path.is_file()
                and not any(
                    part in {"Intermediate", "Saved", "Binaries", ".git", "build"}
                    for part in path.relative_to(play.delivery.source).parts
                )
            ),
            key=lambda path: (path.parent.name.casefold() != "demos", str(path)),
        )
        # Keep each model call within the existing manual reader's input budget.
        # Verify a citation against its own source before accepting a supporting document.
        for document in documents:
            with document.open("r", encoding="utf-8-sig", errors="replace") as source:
                overlap = ""
                while missing_notes:
                    chunk = source.read(24000)
                    if not chunk:
                        break
                    text = overlap + chunk
                    overlap = text[-4000:]
                    if not text.strip():
                        continue
                    additional = read_manual(text)
                    for field in missing_notes:
                        if additional[field] and additional[field] in text:
                            excerpts[field] = additional[field]
                            locations[field] = str(
                                document.relative_to(play.delivery.source)
                            )
                    missing_notes = [key for key in missing_notes if not excerpts[key]]
            if not missing_notes:
                break
    audit = context.output / "manual.json"
    audit.write_text(json.dumps({"excerpts": excerpts, "sources": locations}, indent=2))
    missing = [k for k, excerpt in excerpts.items() if not excerpt]
    if missing:
        return CheckResult(
            play.check,
            "failed",
            "The manual lacks " + ", ".join(missing) + ".",
            (audit.name,),
        )
    map_audit = context.output / "manual-map.json"
    if not verify_manual_map(
        play.delivery.source, excerpts["map"], play.delivery.readme, map_audit
    ):
        return CheckResult(
            play.check,
            "failed",
            "The map cited in the README could not be followed to a labelled arena map.",
            (audit.name, map_audit.name),
        )
    # Version statements need to identify the engine and match the engine used for this clean build.
    version_file = Path("/opt/unreal/Engine/Build/Build.version")
    version = json.loads(version_file.read_text())
    version_text = excerpts["engine_version"]
    expected = f"{version['MajorVersion']}.{version['MinorVersion']}"
    matches = ENGINE_VERSION.findall(version_text)
    if not any(m == expected or m.startswith(expected + ".") for m in matches):
        return CheckResult(
            play.check,
            "failed",
            "The README's UE version disagrees with the clean build environment.",
            (audit.name,),
        )
    excerpt = "\n".join(excerpts[key] for key in ("host", "join", "local_pair"))
    evidence = play_manual(play.room, play.pilot, excerpt)
    proof = review_evidence(
        play.judge,
        play.room,
        play.check,
        "Two independently launched clients host and join the same room using the public controls. "
        "The guest changes a seat, and both clients visibly agree on that change. Verify the "
        "actual connection, user inputs and shared result from the native captures.",
        evidence,
        context.output,
    )
    return CheckResult(
        play.check,
        proof.status,
        proof.reason,
        (audit.name, map_audit.name, *proof.evidence),
        proof.measurements,
    )
