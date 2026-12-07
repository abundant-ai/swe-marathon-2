"""Task families and a registry to rebuild one from its name and parameters."""

from __future__ import annotations

from typing import Any

from delay_lab.families.base import ExactQuantities, Family, State, StepResult, Twin
from delay_lab.families.causal_switch import CausalSwitch
from delay_lab.families.key_door import KeyDoor
from delay_lab.families.tmaze import ActiveTMaze, DelayedTMaze, PassiveTMaze

FAMILIES: dict[str, type[Family]] = {
    "passive_tmaze": PassiveTMaze,
    "active_tmaze": ActiveTMaze,
    "delayed_tmaze": DelayedTMaze,
    "key_door": KeyDoor,
    "causal_switch": CausalSwitch,
}


def build_family(name: str, params: dict[str, Any]) -> Family:
    """Construct a family from its registry name and constructor arguments.

    Args:
        name: A key of :data:`FAMILIES`.
        params: Keyword arguments, as returned by ``Family.params``.

    Raises:
        KeyError: Unknown family name.
        TypeError, ValueError: Invalid parameters.
    """
    return FAMILIES[name](**params)


__all__ = ["FAMILIES", "ActiveTMaze", "CausalSwitch", "DelayedTMaze", "ExactQuantities", "Family", "KeyDoor",
           "PassiveTMaze", "State", "StepResult", "Twin", "build_family"]
