"""Capacity controls built from the requested 40-player squad rules."""

from dataclasses import replace

import pytest
from verifier.checks.test_match import (
    ClientConnection,
    RosterView,
    can_start,
    check_capacity,
)


@pytest.mark.parametrize("player_count", range(1, 46))
def test_all_lobby_sizes(player_count: int) -> None:
    """Only two to ten full squads can start when every occupied seat is ready.

    Args:
        player_count: Number of individually named, ready clients requesting seats.
    """
    seats = {f"client-{n}": n // 4 for n in range(player_count)}
    assert can_start(seats, frozenset(seats)) == (player_count in range(8, 41, 4))


def test_forty_distinct_admissions_and_one_explicit_refusal() -> None:
    """A waiting room, a duplicate connection and conflicting peer views earn no capacity credit."""
    clients = tuple(
        ClientConnection(
            f"name-{n}", f"launch-{n}", f"endpoint-{n}", "one-room", "playing"
        )
        for n in range(40)
    )
    seats = {client.name: n // 4 for n, client in enumerate(clients)}
    overflow = ClientConnection(
        "name-40", "launch-40", "endpoint-40", "one-room", "room-full"
    )
    rosters = (
        RosterView(clients[0].name, seats),
        RosterView(clients[-1].name, dict(seats)),
    )
    assert check_capacity(clients, overflow, rosters)
    assert not check_capacity(clients[:-1], overflow, rosters)
    assert not check_capacity(clients, replace(overflow, screen="waiting"), rosters)
    assert not check_capacity(clients, replace(overflow, room_id="other-room"), rosters)
    assert not check_capacity(
        clients, replace(overflow, launch_id=clients[0].launch_id), rosters
    )
    assert not check_capacity(clients, overflow, (rosters[0], rosters[0]))
    invalid_seats = {**seats, clients[-1].name: 0}
    assert not check_capacity(
        clients, overflow, (rosters[0], replace(rosters[1], seats=invalid_seats))
    )
    for bad_client in (
        replace(clients[-1], socket_id=clients[0].socket_id),
        replace(clients[-1], name=clients[0].name),
        replace(clients[-1], screen="waiting"),
        replace(clients[-1], launch_id=""),
    ):
        assert not check_capacity((*clients[:-1], bad_client), overflow, rosters)
