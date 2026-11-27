"""The game loop imports the submitted transition from this module."""

import jax
from expedition.state import EnvState


def step(
    key: jax.Array, state: EnvState, action: jax.Array
) -> tuple[EnvState, jax.Array, jax.Array]:
    """Advance a single turn and report its reward and terminal flag.

    Args:
        key: Independent random key for this turn.
        state: The nine loaded floors and the player's current state.
        action: Scalar action ID from the keyboard or rollout controller.

    Returns:
        The next state, scalar float32 reward and scalar Boolean terminal flag.
    """
    raise NotImplementedError("Implement the transition in /app/game/rules.py")
