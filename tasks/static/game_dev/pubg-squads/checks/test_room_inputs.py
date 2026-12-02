"""Validate the actual input mapping used by the isolated native-room worker."""

from pathlib import Path
from unittest.mock import Mock

import pytest
from room_worker import input_arguments
from verifier.application.media import Display


def test_motion_and_input_stay_inside_assigned_desktop() -> None:
    """The native controller preserves signed look motion, precise clicks, and key releases."""
    client = Mock(display=Display("seat", 100, Path("/private/authority"), 1280, 720))
    assert input_arguments(client, {"op": "look", "x": -22, "y": 8}) == (
        "mousemove_relative",
        "--",
        "-22",
        "8",
    )
    assert input_arguments(client, {"op": "click", "x": 1279, "y": 719})[-2:] == (
        "click",
        "1",
    )
    assert input_arguments(client, {"op": "hold", "key": "w", "ms": 125})[-2:] == (
        "keyup",
        "w",
    )
    assert input_arguments(
        client, {"op": "click", "button": 3, "x": 100, "y": 75, "ms": 1200}
    ) == ("mousemove", "100", "75", "mousedown", "3", "sleep", "1.2", "mouseup", "3")
    jump = {
        "op": "hold",
        "key": "w",
        "ms": 2000,
        "modifier": "Shift_L",
        "tap_during_hold": "space",
    }
    assert input_arguments(client, jump) == (
        "keydown",
        "Shift_L",
        "keydown",
        "w",
        "sleep",
        "1.0",
        "keydown",
        "space",
        "sleep",
        "0.12",
        "keyup",
        "space",
        "sleep",
        "0.88",
        "keyup",
        "w",
        "keyup",
        "Shift_L",
    )
    for bad in (
        {**jump, "ms": 150},
        {**jump, "tap_during_hold": "w"},
        {**jump, "modifier": "Tab"},
        {"op": "click", "button": 3, "x": 100, "y": 75, "ms": 6000},
        {"op": "click", "x": 1280, "y": 719},
        {"op": "key", "key": "F12"},
        {"op": "hold", "key": "w", "ms": -1},
    ):
        with pytest.raises(ValueError):
            input_arguments(client, bad)


def test_host_port_waits_for_the_room_to_open(monkeypatch: pytest.MonkeyPatch) -> None:
    """The address field on the old main menu cannot identify the port of the new room.

    Args:
        monkeypatch: Supplies two native observations from opposite sides of the transition.
    """
    from types import SimpleNamespace

    from verifier.application import lobby

    menu = SimpleNamespace(words="Host a room 127.0.0.1:7777", lines=())
    room_screen = SimpleNamespace(words="Squad room", lines=())
    views = iter((menu, room_screen))
    monkeypatch.setattr(lobby, "sample", lambda *_: next(views))
    monkeypatch.setattr(lobby.time, "sleep", lambda _: None)
    room = Mock()
    room.send.side_effect = [{"sockets": []}, {"sockets": [{"port": 8123}]}]
    assert lobby.host_port(room, set()) == 8123
    assert room.send.call_count == 2


def test_guest_waits_for_a_readable_join_menu(monkeypatch: pytest.MonkeyPatch) -> None:
    """Join from the confirmed native button even when the first guest frame was dark.

    Args:
        monkeypatch: Supplies the address and button only through the menu readiness wait.
    """
    from verifier.application import lobby
    from verifier.application.desktop import TextLine
    from verifier.application.navigation import Screen

    room = Mock()
    menu = Screen(
        Path("guest.png"),
        Mock(),
        (
            TextLine("127.0.0.1:7777", 521, 362, 584, 373),
            TextLine("Join room", 660, 429, 729, 443),
        ),
    )
    ready = Mock(return_value=menu)
    monkeypatch.setattr(lobby, "wait_control", ready)
    monkeypatch.setattr(
        lobby, "sample", Mock(side_effect=AssertionError("premature guest capture"))
    )
    monkeypatch.setattr(
        lobby, "exercise", Mock(side_effect=AssertionError("readable native button"))
    )
    lobby.join_address(room, Mock(), 1, 7777)
    ready.assert_called_once_with(room, 1, lobby.JOIN, timeout=65)
    room.send.assert_called_once_with(1, "click", x=694, y=436)
