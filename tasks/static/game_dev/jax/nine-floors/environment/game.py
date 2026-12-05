"""Nine Floors: your implementation of the game."""

from collections.abc import Sequence

import numpy as np


class Game:
    """One game in progress."""

    def __init__(self, level: dict) -> None:
        """Start from a level.

        Raises:
            ValueError: The level is malformed.
        """
        raise NotImplementedError

    def step(self, action: int, rolls: Sequence[float]) -> tuple[float, bool]:
        """Play one turn and return its reward and whether the game has ended.

        Raises:
            ValueError: The action or the rolls are invalid.
        """
        raise NotImplementedError

    def frame(self) -> np.ndarray:
        """Return the current view as a new (208, 176, 3) uint8 array."""
        raise NotImplementedError
