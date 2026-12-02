"""Try an unavailable room, then use the same guest window to join the real host."""

from __future__ import annotations

import json
import re
import time
from dataclasses import asdict
from pathlib import Path

from pydantic_ai import Agent
from verifier.application.controller import Room
from verifier.application.gameplay_failure import IncompleteInteraction
from verifier.application.lobby import JOIN, native_capture, navigate, type_room_address
from verifier.application.navigation import sample, wait_control
from verifier.application.review import Evidence, exercise, review_evidence
from verifier.judging.pilot import Plan
from verifier.judging.sequence import review_sequence
from verifier.judging.visual import VisualDecision
from verifier.scoring import CheckResult


def recovery(
    room: Room,
    pilot: Agent[None, Plan],
    judge: Agent[None, VisualDecision],
    port: int | None,
    output: Path,
) -> CheckResult:
    """Capture the failed address, its visible error and the recovered guest's roster change.

    Args:
        room: Isolated LAN with an existing host and a guest.
        pilot: Ordinary input fallback when menus use unfamiliar field labels.
        judge: Independent reviewer of the before-and-after native views.
        port: Listening port observed during this room's initial two-person setup.
        output: Private directory for the complete input and frame evidence.

    Returns:
        Reviewed verdict for the published joining and recovery requirement.
    """
    slot = 2
    room.send(slot, "launch")
    views = []
    opening = room.send(slot, "frame")
    views.append(opening)
    if wait_control(room, slot, JOIN, 90) is None:
        menu = exercise(
            room,
            pilot,
            "On this guest, open the screen for connecting by network address. "
            "Leave the address field visible without submitting it.",
            (slot,),
            turns=6,
            input_slots=(slot,),
        )
        views.extend(menu.views)
    actual = port or 7777
    unused = 7 if actual == 9 else 9
    for attempt, address in enumerate((f"127.0.0.1:{unused}", f"127.0.0.1:{actual}")):
        field = sample(room, slot)
        if not type_room_address(room, slot, field, address):
            typed = exercise(
                room,
                pilot,
                f"Use only the new guest at seat 2. Replace the address field with {address} and leave the field visible before joining.",
                (slot,),
                turns=6,
            )
            views.extend(typed.views)
        views.append(room.send(slot, "frame"))
        navigate(
            room,
            pilot,
            slot,
            JOIN,
            "Press Join on the guest window using the address already entered.",
        )
        if attempt == 0:
            started = time.monotonic()
            deadline = started + 150
            next_visual = started + 5
            observations = []
            observed_frames = []
            while time.monotonic() < deadline:
                screen = sample(room, slot)
                if re.search(
                    r"failed|failure|could not|couldn.t|cannot connect|can.t connect|"
                    r"timed?\s*out|unreachable|invalid|no room|not found|unable to|"
                    r"lost connection|address error|connection refused|server offline",
                    screen.words,
                    re.IGNORECASE,
                ):
                    views.append(
                        {
                            **asdict(screen.frame),
                            "slot": slot,
                            "launch_id": screen.launch_id,
                        }
                    )
                    break
                if time.monotonic() >= next_visual:
                    # Keep the actual sampled frame, including a brief icon or unfamiliar wording.
                    observations.append(native_capture(screen))
                    observed_frames.append(
                        {
                            **asdict(screen.frame),
                            "slot": slot,
                            "launch_id": screen.launch_id,
                        }
                    )
                    decision = review_sequence(
                        judge,
                        "The guest screen visibly tells the player that the attempted room "
                        "could not be joined. A still-pending request or the ordinary Join menu "
                        "alone does not establish an error. Any clear wording or symbol can show it.",
                        tuple(observations[-3:]),
                        (),
                        output / f"room.join-address-{len(observations)}.json",
                        evidence_type="state",
                    )
                    if decision.outcome == "demonstrated":
                        views.extend(observed_frames[-3:])
                        break
                    next_visual = time.monotonic() + 15
                time.sleep(0.8)
            else:
                views.append(room.send(slot, "frame"))
                raise IncompleteInteraction(
                    "Could not observe the result of the unavailable loopback address"
                )
    choice = re.compile(
        r"(?:join\s+)?(?:team|squad)\s*[#:-]?\s*0?2(?:\s*\(?[0-4]/4\)?)?", re.IGNORECASE
    )
    views.extend(room.send(seat, "frame") for seat in (slot, 0))
    navigate(
        room,
        pilot,
        slot,
        choice,
        "Choose a different squad on the recovered guest and keep it unready.",
        timeout=35,
    )
    time.sleep(0.5)
    views.extend(room.send(seat, "frame") for seat in (slot, 0, 1))
    if any(
        row["launch_id"] != opening["launch_id"] for row in views if row["slot"] == slot
    ):
        raise RuntimeError("The guest was relaunched during the recovery test")
    records = (room.root / "events.jsonl").read_text().splitlines()
    actions = [
        {
            key: row[key]
            for key in ("slot", "op", "sequence", "ms", "input", "delivered")
            if key in row
        }
        for line in records
        if (row := json.loads(line))["sequence"] >= opening["sequence"]
        and row.get("delivered")
    ]
    criterion = (
        "The new guest enters an unavailable address and sees the failed attempt. On the same desktop "
        "it corrects the address and joins the already running host. The guest changes squad and the "
        "change appears on the host's roster. Compare the guest and host before and after the selection."
    )
    return review_evidence(
        judge,
        room,
        "room.join",
        criterion,
        Evidence(tuple(views), tuple(actions), "finished", ""),
        output,
    )
