"""Observe a late join, an ordinary disconnect, a reconnect and a host shutdown in one round."""

from __future__ import annotations

import json
from pathlib import Path

from pydantic_ai import Agent
from verifier.application.controller import Room
from verifier.application.gameplay_failure import IncompleteInteraction
from verifier.application.lobby import join_address
from verifier.application.review import Evidence, exercise, review_evidence
from verifier.judging.pilot import Plan
from verifier.judging.visual import VisualDecision
from verifier.scoring import CheckResult


def observe_reconnect(
    room: Room,
    pilot: Agent[None, Plan],
    judge: Agent[None, VisualDecision],
    port: int | None,
    output: Path,
) -> CheckResult:
    """Disconnect a real client, reconnect its original profile and then stop the host.

    Args:
        room: Running two-squad round with eight independently launched clients.
        pilot: Input planner used only for operating the public menus.
        judge: Independent reviewer of the captured player views and lifecycle events.
        port: Port advertised when the host started the room.
        output: Private parent directory in which this check retains its evidence.

    Returns:
        An observed result for the behavior across both disconnects.

    Raises:
        RuntimeError: The necessary network membership or capture could not be established.
    """
    frames: list[dict] = []
    actions: list[dict] = []

    def collect(*slots: int) -> list[dict]:
        """Capture the current native views of the requested seats in chronological order.

        Args:
            slots: Live client indices whose public views support this stage.

        Returns:
            The same rows retained in the private evidence log.
        """
        batch = [room.send(slot, "frame") for slot in slots]
        frames.extend(batch)
        return batch

    def observe_players(objective: str, slots: tuple[int, ...]) -> None:
        """Exercise public controls and retain the independent player screens and inputs.

        Args:
            objective: Visible round condition to wait for or normal input to perform.
            slots: Initial viewpoints for this stage.
        """
        evidence = exercise(room, pilot, objective, slots, turns=14)
        frames.extend(evidence.views)
        actions.extend(evidence.inputs)

    def join(slot: int, address_port: int | None) -> None:
        """Launch an independent native player and retain its join attempt and connection.

        Args:
            slot: New or previously closed player profile.
            address_port: Port observed on the intended host.
        """
        actions.append(room.send(slot, "launch"))
        join_address(room, pilot, slot, address_port)
        actions.append(room.send(slot, "endpoints"))

    _, active, _ = collect(0, 1, 4)
    original_launch = active["launch_id"]
    observe_players(
        "On seat 1, take one visible item from the ground and show its name and quantity "
        "in the inventory. Meet seat 0 beside a recognizable landmark. On seat 0, keep "
        "the teammate in view and show the squad and living-player counts.",
        (0, 1, 4),
    )
    join(8, port)
    observe_players(
        "Show the ninth guest's waiting view while the other eight players remain in "
        "the same live round. Keep the current round in progress.",
        (0, 4, 8),
    )
    actions.append(room.send(1, "close"))
    observe_players(
        "On seat 0, look where the disconnected teammate stood, approach within two metres "
        "and open the dropped container. Show its contents, take the item seat 1 was carrying "
        "and show it in the recipient's inventory. On seat 4, move and show the active round "
        "and updated living count.",
        (0, 4),
    )
    join(1, port)
    _, rejoined, _ = collect(0, 1, 4)
    if rejoined["launch_id"] == original_launch or rejoined["name"] != active["name"]:
        raise RuntimeError(
            "The returning player did not relaunch with the original profile"
        )
    observe_players(
        "Show the returning player's waiting state alongside the continuing round "
        "on seat 0. The returning player should stay in the waiting lobby.",
        (0, 1, 4),
    )
    actions.append(room.send(0, "close"))
    observe_players(
        "On seat 4, wait for the closed server to be detected, return to the main menu "
        "and host a new room. Allow time for the network timeout.",
        (4,),
    )
    new_endpoints = room.send(4, "endpoints")["sockets"]
    observed_ports = {s["port"] for s in new_endpoints}
    new_port = (
        port
        if port in observed_ports
        else next(iter(observed_ports))
        if len(observed_ports) == 1
        else None
    )
    join(9, new_port)
    observe_players(
        "Use seats 4 and 9. The guest joins the newly created room and changes squad. "
        "Show the same new membership on both clients.",
        (4, 9),
    )
    topology = {
        "new_host_endpoints": new_endpoints,
        "new_guest_endpoints": room.send(9, "endpoints")["sockets"],
        "original_launch": original_launch,
        "reconnected_launch": rejoined["launch_id"],
    }
    path = output / "room.during-membership.json"
    path.write_text(json.dumps(topology, indent=2))
    result = review_evidence(
        judge,
        room,
        "room.during",
        "A ninth player waits while the current round continues. One active player's client closes. "
        "At the departed player's last position another player finds and takes the same item "
        "they visibly carried before disconnecting. The remaining players keep playing and "
        "the disconnected person waits after reconnecting. When the "
        "original host closes, another player returns to the usable menu, creates a fresh room and "
        "sees a newly joined guest change squad there.",
        Evidence(tuple(frames), tuple(actions), "observed", ""),
        output,
    )
    if result.status == "passed" and not (
        topology["new_host_endpoints"] and topology["new_guest_endpoints"]
    ):
        raise IncompleteInteraction(
            "The two new lobby members had no attributable native transport"
        )
    return CheckResult(
        result.check, result.status, result.reason, (*result.evidence, path.name)
    )
