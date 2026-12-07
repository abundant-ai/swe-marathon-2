"""Per-step features the learned trace network reads.

The features depend only on the target and behavior probabilities of the
taken action, never on Q, rewards, or the discount. Q-independence keeps the
operator affine in Q. Leaving out the discount matters too: g_t is 0 exactly
when transition t terminates, so a trace that reads g_t is correlated with
the step's temporal-difference error under stochastic termination and moves
the fixed point away from Q^pi (see the paper).
"""

from __future__ import annotations

import numpy as np

NUM_FEATURES = 3
RATIO_FLOOR = 1e-9


def ratio(pi: np.ndarray, mu: np.ndarray) -> np.ndarray:
    """pi / mu with the expression language's protected division (0 where |mu| < 1e-9)."""
    safe = np.where(np.abs(mu) < RATIO_FLOOR, 1.0, mu)
    return np.where(np.abs(mu) < RATIO_FLOOR, 0.0, pi / safe)


def features(pi: np.ndarray, mu: np.ndarray) -> np.ndarray:
    """Stack the trace network's inputs along a new last axis.

    Args:
        pi: Target probabilities of the taken actions, any shape.
        mu: Behavior probabilities, same shape.

    Returns:
        Array of shape ``pi.shape + (3,)``: pi, mu, and the clipped log ratio / 3.
    """
    log_ratio = np.clip(np.log(np.maximum(ratio(pi, mu), 1e-6)), -6.0, 6.0) / 3.0
    return np.stack([pi, mu, log_ratio], axis=-1)
