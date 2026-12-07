"""Key-to-door: a key picked up at the start matters only at a door after a distractor phase.

Step 0 is the key room; ``pickup`` takes the key. The next ``distractor``
steps pass whatever the agent does and pay Gaussian rewards with mean 0 and
standard deviation ``scale``. The last step is the door: ``open`` with the key
pays 1, ``open`` without it costs 0.1, any other action pays 0. With
``visible_inventory`` the observation shows whether the agent holds the key.

Semantic actions: 0 pickup, 1 open, 2 wait.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

import numpy as np

from delay_lab.families.base import ExactQuantities, Family, State, StepResult, Twin

PICKUP, OPEN, WAIT = range(3)
KEY_ROOM, APPLES, APPLES_KEY, DOOR, DOOR_KEY = range(5)
DOOR_COST = 0.1


@dataclass(frozen=True)
class KeyDoor(Family):
    """Key-to-door with a distractor phase.

    Attributes:
        distractor: Number of distractor steps D between the key room and the door, 0 or more.
        scale: Standard deviation of each distractor reward.
        visible_inventory: Whether observations after the key room show the key.
        twin_kind: ``none``, ``memory`` (the key pays at once: 0.9 on pickup and
            0.1 for opening with it), or ``credit`` (inventory shown).
    """

    distractor: int
    scale: float = 0.0
    visible_inventory: bool = False
    twin_kind: Twin = "none"
    name = "key_door"

    def __post_init__(self) -> None:
        if self.distractor < 0 or self.scale < 0:
            raise ValueError("key_door needs distractor >= 0 and scale >= 0")

    @property
    def params(self) -> dict[str, Any]:
        return {"distractor": self.distractor, "scale": self.scale, "visible_inventory": self.visible_inventory,
                "twin_kind": self.twin_kind}

    @property
    def num_semantic_actions(self) -> int:
        return 3

    @property
    def wait_action(self) -> int:
        return WAIT

    @property
    def num_symbols(self) -> int:
        return 5

    @property
    def length(self) -> int:
        """Every episode lasts D + 2 steps."""
        return self.distractor + 2

    @property
    def shows_key(self) -> bool:
        """Whether observations show the inventory."""
        return self.visible_inventory or self.twin_kind == "credit"

    def initial(self) -> tuple[np.ndarray, State]:
        return np.ones(1), {"t": np.zeros(1, np.int64), "key": np.zeros(1, np.int64)}

    def step(self, state: State, actions: np.ndarray) -> StepResult:
        t, key = state["t"], state["key"]
        memory_twin = self.twin_kind == "memory"
        at_key, at_door = t == 0, t == self.length - 1
        new_key = np.where(at_key, (actions == PICKUP).astype(np.int64), key)
        opened = at_door & (actions == OPEN)
        mean = np.where(at_key & (actions == PICKUP) & memory_twin, 1.0 - DOOR_COST, 0.0)
        paid = DOOR_COST if memory_twin else 1.0
        mean = mean + np.where(opened, np.where(key > 0, paid, -DOOR_COST), 0.0)
        std = np.where(~at_key & ~at_door, self.scale, 0.0)
        return StepResult({"t": t + 1, "key": new_key}, mean, std, at_door)

    def symbols(self, state: State) -> np.ndarray:
        t, key = state["t"], state["key"]
        shown = key if self.shows_key else np.zeros_like(key)
        room = np.where(t == self.length - 1, DOOR + shown, APPLES + shown)
        return np.where(t == 0, KEY_ROOM, room).astype(np.int64)

    def decision(self, state: State) -> np.ndarray:
        return state["t"] == 0

    def decision_options(self) -> tuple[int, ...]:
        return (PICKUP, WAIT)

    def correct_option(self, state: State) -> np.ndarray:
        return np.full(len(state["t"]), PICKUP, np.int64)

    def cue(self, state: State) -> np.ndarray:
        return np.full(len(state["t"]), -1, np.int64)

    def exact(self) -> ExactQuantities:
        memory = 1 if self.shows_key else self.length
        credit = 1 if self.twin_kind == "memory" else self.length
        return ExactQuantities(1.0, 0.5, memory, memory, credit, 1.0, self.length, self.length)

    def twin(self, kind: Twin) -> Family:
        return replace(self, twin_kind=kind)
