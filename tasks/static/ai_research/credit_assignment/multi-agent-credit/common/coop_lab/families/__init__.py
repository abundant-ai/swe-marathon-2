"""Game families and a single entry point to build any of them.

``make_game(family, **params)`` dispatches to the family's builder; see each
module for its parameters. ``FAMILIES`` lists the family names.
"""

from __future__ import annotations

from collections.abc import Callable

from coop_lab.families.climb import make_climb
from coop_lab.families.coalition import make_coalition
from coop_lab.families.grid import make_coupled_grid
from coop_lab.families.partial import make_partial
from coop_lab.families.random_game import make_random_game
from coop_lab.families.relay import make_relay
from coop_lab.game import TeamGame

BUILDERS: dict[str, Callable[..., TeamGame]] = {
    "climb": make_climb,
    "relay": make_relay,
    "coalition": make_coalition,
    "coupled_grid": make_coupled_grid,
    "random_game": make_random_game,
    "partial": make_partial,
}
FAMILIES = tuple(BUILDERS)


def make_game(family: str, **params) -> TeamGame:
    """Build a game of ``family`` with the builder's keyword parameters.

    Raises:
        ValueError: Unknown family or parameters out of range.
    """
    if family not in BUILDERS:
        raise ValueError(f"unknown family {family!r}; choose from {FAMILIES}")
    return BUILDERS[family](**params)
