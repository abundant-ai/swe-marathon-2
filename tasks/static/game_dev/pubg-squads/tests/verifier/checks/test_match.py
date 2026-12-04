"""Compare trusted observations of lobby membership, eliminations and the final result."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal


def can_start(seats: Mapping[str, int | str], ready: frozenset[str]) -> bool:
    """Apply the public countdown condition to independently identified clients.

    Args:
        seats: Joined player identities mapped to stable squad identifiers.
        ready: Identities with a ready indication on a shared lobby view.

    Returns:
        True for two to ten complete squads with every seated player ready.
    """
    counts = Counter(seats.values())
    return (
        2 <= len(counts) <= 10 and set(counts.values()) == {4} and set(seats) == ready
    )


def settled_result(
    seats: Mapping[str, int | str], living: frozenset[str]
) -> tuple[str, int | str | None]:
    """Derive the match result only after the simultaneous server update settles.

    Args:
        seats: Immutable membership at this round's start.
        living: All surviving players after that update, across every squad.

    Returns:
        A phase and optional winner, allowing already eliminated teammates to keep credit.

    Raises:
        ValueError: Captured memberships are inconsistent or the active round had invalid squads.
    """
    if not can_start(seats, frozenset(seats)) or not living.issubset(seats):
        raise ValueError("Incomplete or inconsistent match roster")
    squads = {seats[player] for player in living}
    if not squads:
        return "draw", None
    if len(squads) == 1:
        return "win", next(iter(squads))
    return "active", None


@dataclass(frozen=True)
class ClientConnection:
    """One admission attempt recorded by the supervisor, in a shared room session.

    The supervisor gives each independent client launch an identity, attributes
    its connected socket, and reads its admission state from its own screen.
    Socket identities include protocol and local/remote addresses and ports.
    """

    name: str
    launch_id: str
    socket_id: str
    room_id: str
    screen: Literal["playing", "room-full", "waiting", "menu"]


@dataclass(frozen=True)
class RosterView:
    """Room evidence sampled from an identified independent client."""

    observer: str
    seats: Mapping[str, int | str]


def check_capacity(
    clients: tuple[ClientConnection, ...],
    overflow: ClientConnection,
    rosters: tuple[RosterView, ...],
) -> bool:
    """Confirm one full room, ten complete squads, and a refused additional client.

    Args:
        clients: Forty first-party launch and transport records paired with the
            game state observed after the lobby starts. The listen host, if any,
            has a separate host-local transport identity.
        overflow: Fresh 41st launch whose own screen was sampled while the other
            forty held their seats.
        rosters: Independently captured views of the final full lobby roster after
            the extra connection was refused and before the countdown completed.

    Returns:
        True only when all forty clients took part in the same round, independent
        views agree on the squads, and the extra player was explicitly refused.
    """
    if len(clients) != 40 or overflow.screen != "room-full":
        return False
    attempts = (*clients, overflow)
    if any(
        not (c.name and c.launch_id and c.socket_id and c.room_id) for c in attempts
    ):
        return False
    names = {c.name for c in clients}
    if (
        len({c.name for c in attempts}) != 41
        or len({c.launch_id for c in attempts}) != 41
    ):
        return False
    if (
        len({c.socket_id for c in attempts}) != 41
        or len({c.room_id for c in attempts}) != 1
    ):
        return False
    if any(c.screen != "playing" for c in clients):
        return False
    observers = {view.observer for view in rosters}
    if len(observers) < 2 or not observers.issubset(names):
        return False
    seats = rosters[0].seats
    if set(seats) != names or not can_start(seats, frozenset(names)):
        return False
    return all(view.seats == seats for view in rosters)
