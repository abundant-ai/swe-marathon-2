"""td_learner: a stable, long-horizon off-policy value learner.

Public API
----------
``make_learner(spec, mode)`` returns a fresh :class:`Learner` for one
environment instance.  The learner estimates action values with linear
function approximation, ``q_values(x, a) = phi(x, a) . theta``, and is
picklable, deterministic, and memory-light.

The algorithm is described in ``algorithm.py`` and in the paper at
``/app/report/paper.md``.
"""

from __future__ import annotations

from typing import Literal

from credit_lab.types import EnvSpec

from .config import LearnerConfig, config_for
from .learner import LSTDLambdaLearner

__all__ = ["Learner", "LSTDLambdaLearner", "make_learner", "LearnerConfig", "config_for"]


class Learner:
    """Structural alias for the interface returned by :func:`make_learner`."""

    def update(self, episodes): ...
    def q_values(self, feature_index, feature_value): ...


def make_learner(spec: EnvSpec, mode: Literal["evaluation", "control"]) -> LSTDLambdaLearner:
    """Create a fresh learner for one environment instance.

    Args:
        spec: The instance specification (sizes, gamma, mode-independent seed).
        mode: ``"evaluation"`` to estimate Q^pi, ``"control"`` to act greedily.

    Returns:
        A learner implementing the ``credit_lab.types.Learner`` protocol.
    """
    cfg = config_for(spec, mode)
    return LSTDLambdaLearner(spec, mode, cfg)
