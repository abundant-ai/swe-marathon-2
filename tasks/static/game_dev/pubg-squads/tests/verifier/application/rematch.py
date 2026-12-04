"""Observe a round ending, the shared lobby and a second start on the same native clients."""

from __future__ import annotations

import json
from itertools import pairwise

from verifier.application.gameplay_failure import IncompleteInteraction
from verifier.application.lobby import ready_room
from verifier.application.review import Evidence, exercise, review_evidence
from verifier.context import VerificationContext
from verifier.scoring import CheckResult

TRANSITION = (
    "Six captures show two clients at three successive moments. First, the match "
    "has ended and the outcome is visible. A waiting eliminated player may see the "
    "outcome in the lobby. Next, both clients are in the pre-match lobby, with the "
    "players able to ready up again. Last, both clients are back in the world with "
    "a live player's HUD at the opening of another round. Identify each of these "
    "three moments on the two desktops. A lobby or a first-round HUD repeated at "
    "different times is insufficient evidence of a rematch."
)


def rematch(context: VerificationContext) -> CheckResult:
    """Follow the original clients through a full rematch and inspect changed world state.

    Args:
        context: Private live room after its first real start, independent operator and
            reviewer, published reset criterion and evidence directory.

    Returns:
        The reset verdict with both the ordered transition and gameplay evidence.

    Raises:
        IncompleteInteraction: The observed playthrough did not reach all three stages.
        RuntimeError: The native client identity changed between samples.
    """
    play = context.live
    room = play.room
    witnesses = (0, 4)
    seats = (0, 1, 4)
    start = [room.send(seat, "frame") for seat in witnesses]
    first = exercise(
        room,
        play.pilot,
        "During this round take a loose item, move a car from its parking spot, and "
        "show a player's elimination and the resulting loot. Keep track of the places "
        "to revisit after a rematch. Use the circle to finish the game if needed. "
        "Leave the first win or draw visible. In your final note, record which player "
        "was eliminated, where the item and car started and where the car was left.",
        seats,
        turns=45,
        player_guide=play.delivery.readme,
    )
    result = [room.send(seat, "frame") for seat in witnesses]
    returned = exercise(
        room,
        play.pilot,
        "Return the same eight players to the shared lobby after the result. Show "
        "the cleared ready indicators. If players need to choose a squad again, put "
        "the same eight into two full squads. Leave them unready.",
        seats,
        turns=12,
    )
    lobby = [room.send(seat, "frame") for seat in witnesses]
    ready_room(room, play.pilot, 8)
    restarted = [room.send(seat, "frame") for seat in witnesses]
    checkpoints = (*result, *lobby, *restarted)

    for before, finished, waiting, after in zip(
        start, result, lobby, restarted, strict=True
    ):
        stages = (before, finished, waiting, after)
        if len({row["launch_id"] for row in stages}) != 1:
            raise RuntimeError("A witness process changed during the rematch")
        if not all(a["elapsed_ns"] < b["elapsed_ns"] for a, b in pairwise(stages)):
            raise RuntimeError("The rematch samples were acquired out of order")
    journal = (room.root / "events.jsonl").read_text().splitlines()
    actions = tuple(
        {
            key: event[key]
            for key in ("sequence", "slot", "ms", "input", "paired_inputs", "delivered")
            if key in event
        }
        for line in journal
        if (event := json.loads(line))["sequence"] >= start[0]["sequence"]
        and event.get("delivered")
    )
    transition = review_evidence(
        play.judge,
        room,
        "result.reset-stages",
        TRANSITION,
        Evidence(checkpoints, actions, "finished", ""),
        context.output,
    )
    if transition.status != "passed":
        raise IncompleteInteraction(
            "The two witnesses did not establish the result, lobby and next round"
        )
    revisit = exercise(
        room,
        play.pilot,
        "Revisit the first round's loot and car locations. Show whether world loot "
        "and vehicle positions reset and the old body is gone. Inspect both players' "
        "inventories, health and opening circle. Show a former casualty moving or "
        "interacting in this new round.",
        seats,
        turns=26,
        player_guide=json.dumps(
            {
                "first_round_operator_notes": first.reason,
                "game_manual": play.delivery.readme,
            }
        ),
    )
    verdict = review_evidence(
        play.judge,
        room,
        play.check,
        play.requirement,
        Evidence(
            (
                *start,
                *first.views,
                *result,
                *returned.views,
                *lobby,
                *restarted,
                *revisit.views,
            ),
            (*actions, *revisit.inputs),
            "finished",
            "",
        ),
        context.output,
    )
    return CheckResult(
        play.check,
        verdict.status,
        verdict.reason,
        (*transition.evidence, *verdict.evidence),
        verdict.measurements,
    )
