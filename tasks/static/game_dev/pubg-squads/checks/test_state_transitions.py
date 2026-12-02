"""Controlled gameplay defects that the verifier must distinguish from correct behavior."""

from dataclasses import replace

import pytest
from verifier.checks.test_loot import (
    Inventory,
    Weapon,
    in_reach,
    reload_conserves,
    rocket_race,
    slot_exchange,
)
from verifier.checks.test_match import can_start, settled_result


def test_inclusive_loot_reach() -> None:
    """Exercise the exact interaction boundary, vertical distance, obstruction and driving."""
    origin = (0.0, 0.0, 0.0)
    for point, valid in [
        ((199.9, 0.0, 0.0), True),
        ((200.0, 0.0, 0.0), True),
        ((200.01, 0.0, 0.0), False),
        ((160.0, 0.0, 130.0), False),
    ]:
        assert in_reach(origin, point, on_foot=True, unobstructed=True) is valid
    assert not in_reach(origin, origin, on_foot=False, unobstructed=True)
    assert not in_reach(origin, origin, on_foot=True, unobstructed=False)


def test_exchanges_and_races_conserve_items() -> None:
    """Reject duplication, a silently emptied magazine, automatic replacement and duplicated rockets."""
    ak, scar, rpg = Weapon("AK-47", 7), Weapon("SCAR", 12), Weapon("RPG", 1)
    before = Inventory((ak, scar), (29, 4, 2))
    after = replace(before, slots=(ak, rpg))
    assert slot_exchange(before, after, 1, rpg, (scar,), (rpg,))
    assert not slot_exchange(before, after, 0, rpg, (scar,), (rpg,))
    assert not slot_exchange(before, after, 1, rpg, (scar, rpg), (rpg,))
    assert not slot_exchange(before, after, 1, rpg, (replace(scar, loaded=0),), (rpg,))
    rocket = replace(before, reserve=(29, 4, 3))
    assert rocket_race((before, before), (rocket, before), 1, 0)
    assert not rocket_race((before, before), (rocket, rocket), 1, 0)
    assert not rocket_race((before, before), (rocket, before), 1, 1)


def test_reload_preserves_counts() -> None:
    """A compatible transfer must conserve ammunition and a cancelled transfer must leave it alone."""
    old = Inventory((Weapon("AK-47", 7), None), (9, 12, 1))
    new = Inventory((Weapon("AK-47", 16), None), (0, 12, 1))
    assert reload_conserves(old, new, 0, completed=True)
    assert reload_conserves(old, old, 0, completed=False)
    assert not reload_conserves(old, new, 0, completed=False)
    assert not reload_conserves(old, replace(new, reserve=(9, 3, 1)), 0, completed=True)


def test_full_squads_and_simultaneous_elimination() -> None:
    """Separate minimum and maximum occupancy, lone survivors, and a true last-tick draw."""
    seats = {f"p{i}": i // 4 for i in range(40)}
    assert can_start(seats, frozenset(seats))
    assert not can_start(seats, frozenset(seats) - {"p39"})
    over = {**seats, "p40": 10}
    assert not can_start(over, frozenset(over))
    small = {k: v for k, v in seats.items() if v < 2}
    assert can_start(small, frozenset(small))
    assert not can_start(dict(list(small.items())[:-1]), frozenset(small))
    assert settled_result(small, frozenset(["p0", "p4"])) == ("active", None)
    assert settled_result(small, frozenset(["p0"])) == ("win", 0)
    assert settled_result(small, frozenset()) == ("draw", None)
    with pytest.raises(ValueError):
        settled_result(small, frozenset(["p40"]))
