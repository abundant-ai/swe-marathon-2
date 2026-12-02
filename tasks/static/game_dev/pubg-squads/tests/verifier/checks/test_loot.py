"""Check inventories observed before and after real pickup requests."""

from __future__ import annotations

from dataclasses import dataclass
from math import dist, isfinite

WEAPONS = frozenset(("AK-47", "M16", "SCAR", "RPG"))
AMMO = {"AK-47": 0, "M16": 1, "SCAR": 1, "RPG": 2}


@dataclass(frozen=True)
class Weapon:
    """A named weapon and its observed loaded count, retained on exchange or death."""

    name: str
    loaded: int


@dataclass(frozen=True)
class Inventory:
    """Visible weapon slots and reserve counts ordered as 7.62 mm, 5.56 mm, rockets."""

    slots: tuple[Weapon | None, Weapon | None]
    reserve: tuple[int, int, int]

    def valid(self) -> bool:
        """Return whether each captured field has a legal in-game value."""
        return (
            len(self.slots) == 2
            and len(self.reserve) == 3
            and all(type(n) is int and n >= 0 for n in self.reserve)
            and all(
                w is None
                or (w.name in WEAPONS and type(w.loaded) is int and w.loaded >= 0)
                for w in self.slots
            )
        )


def reload_conserves(
    before: Inventory, after: Inventory, slot: int, *, completed: bool
) -> bool:
    """Test a controlled reload without assuming magazine capacity or reload duration.

    Args:
        before: Inventory immediately before the input with room in the magazine.
        after: Stable inventory after completion or interruption and its animation deadline.
        slot: Zero-based weapon slot, recorded by the trusted input controller.
        completed: Whether the route allowed completion or interrupted the action.

    Returns:
        True for an exact compatible transfer, or stable counts on interruption.
    """
    if slot not in (0, 1) or not before.valid() or not after.valid():
        return False
    old, new = before.slots[slot], after.slots[slot]
    if (
        old is None
        or new is None
        or old.name != new.name
        or before.slots[1 - slot] != after.slots[1 - slot]
    ):
        return False
    if not completed:
        return before == after
    delta = new.loaded - old.loaded
    remaining = list(before.reserve)
    remaining[AMMO[old.name]] -= delta
    return delta > 0 and tuple(remaining) == after.reserve


def rocket_race(
    before: tuple[Inventory, Inventory],
    after: tuple[Inventory, Inventory],
    source_before: int,
    source_after: int,
) -> bool:
    """Check that exactly one of two competing clients gained the final rocket.

    Args:
        before: Both clients' inventories immediately before the contested request.
        after: The same clients after both requests settle and the list is reopened.
        source_before: Count in the separately observed body inventory before the race.
        source_after: Count in that source after the clients reopen it.

    Returns:
        True when the final item moved exactly once and all unrelated fields match.
    """
    if source_before != 1 or source_after != 0 or len(before) != 2 or len(after) != 2:
        return False
    changes = []
    for old, new in zip(before, after, strict=True):
        if (
            not old.valid()
            or not new.valid()
            or old.slots != new.slots
            or old.reserve[:2] != new.reserve[:2]
        ):
            return False
        changes.append(new.reserve[2] - old.reserve[2])
    return sorted(changes) == [0, 1]


def slot_exchange(
    before: Inventory,
    after: Inventory,
    slot: int,
    offered: Weapon,
    remaining_at_source: tuple[Weapon, ...],
    original_source: tuple[Weapon, ...],
) -> bool:
    """Check ownership and loaded rounds across a two-slot swap with a world source.

    Args:
        before: Full player inventory before choosing the occupied slot.
        after: Inventory once both the request and its replication have settled.
        slot: The occupied slot explicitly chosen by the player.
        offered: The weapon as measured in the source before the exchange.
        remaining_at_source: Visible source contents after the exchange.
        original_source: Visible weapons originally in the source, including offered.

    Returns:
        True if the player and world have exactly exchanged these two weapon instances.
    """
    from collections import Counter

    if (
        not before.valid()
        or not after.valid()
        or slot not in (0, 1)
        or None in before.slots
    ):
        return False
    if offered not in original_source or before.reserve != after.reserve:
        return False
    displaced = before.slots[slot]
    if (
        displaced is None
        or after.slots[slot] != offered
        or after.slots[1 - slot] != before.slots[1 - slot]
    ):
        return False
    source = list(original_source)
    source.remove(offered)
    source.append(displaced)
    return Counter(source) == Counter(remaining_at_source)


def in_reach(
    foot_cm: tuple[float, float, float],
    source_cm: tuple[float, float, float],
    *,
    on_foot: bool,
    unobstructed: bool,
) -> bool:
    """Compute the brief's inclusive 3D interaction predicate for independent observations.

    Args:
        foot_cm: World-space foot position measured in Unreal centimetres.
        source_cm: World-space ground anchor of the queried body or loose item.
        on_foot: Whether the observed actor is outside a vehicle.
        unobstructed: Whether the segment between the two anchors is clear.

    Returns:
        True only for a clear, on-foot interaction within 200 Unreal centimetres.
    """
    return (
        on_foot
        and unobstructed
        and len(foot_cm) == len(source_cm) == 3
        and all(isfinite(v) for v in foot_cm + source_cm)
        and dist(foot_cm, source_cm) <= 200
    )
