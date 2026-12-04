"""The game behind the public interface: load a level, play turns, read frames."""

from collections.abc import Sequence
from typing import Any

import jax
import jax.numpy as jnp
import numpy as np

from . import dice, levels
from .constants import Action
from .logic import game_step, is_game_over
from .render import make_pixel_renderer

ACTIONS = len(Action)
ROLLS = dice.TAPE
FRAME_SHAPE = (208, 176, 3)

_turn = jax.jit(
    lambda rolls, state, action: game_step(
        rolls, state, action, levels.PARAMS, levels.STATIC
    )
)
_over = jax.jit(lambda state: is_game_over(state, levels.PARAMS, levels.STATIC))
_picture = None


def _draw(state: Any) -> np.ndarray:
    """Render one frame, building the compiled renderer on first use."""
    global _picture
    if _picture is None:
        with jax.ensure_compile_time_eval():
            render = make_pixel_renderer()
        _picture = jax.jit(lambda s: render(s).astype(jnp.uint8))
    return np.array(_picture(state), dtype=np.uint8)


class Game:
    """One game in progress."""

    def __init__(self, level: dict) -> None:
        """Start from a level.

        Args:
            level: A level in the public format.

        Raises:
            ValueError: The level is malformed.
        """
        self._state = levels.load(level)
        self._done = False

    def step(self, action: int, rolls: Sequence[float]) -> tuple[float, bool]:
        """Play one turn.

        Args:
            action: An action ID.
            rolls: This turn's random numbers, each at least 0 and below 1.

        Returns:
            The turn's reward and whether the game has ended.

        Raises:
            ValueError: The action or the rolls are invalid.
        """
        if isinstance(action, bool) or not isinstance(action, (int, np.integer)):
            raise ValueError("action must be an integer")  # noqa: TRY004
        if not 0 <= int(action) < ACTIONS:
            raise ValueError(f"action must be between 0 and {ACTIONS - 1}")
        try:
            tape = np.asarray(rolls, dtype=np.float64)
        except (TypeError, ValueError):
            raise ValueError("rolls must be numbers") from None
        if tape.shape != (ROLLS,):
            raise ValueError(f"a turn takes exactly {ROLLS} rolls")
        if not np.all((tape >= 0.0) & (tape < 1.0)):
            raise ValueError("each roll must be at least 0 and below 1")
        if self._done:
            return 0.0, True
        tape32 = tape.astype(np.float32)
        tape32 = np.minimum(tape32, np.nextafter(np.float32(1.0), np.float32(0.0)))
        self._state, reward = _turn(
            jnp.asarray(tape32), self._state, jnp.int32(int(action))
        )
        self._done = bool(_over(self._state))
        return float(reward), self._done

    def frame(self) -> np.ndarray:
        """Return the current view as a new (208, 176, 3) uint8 array."""
        return _draw(self._state)
