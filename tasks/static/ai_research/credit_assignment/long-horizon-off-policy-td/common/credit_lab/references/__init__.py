"""Reference learners, all behind the ``make_learner(spec, mode)`` interface.

Use ``reference(name, **overrides)`` to get a factory with chosen settings,
for example ``reference("retrace", lam=0.95, alpha=0.05)``. ``REFERENCES``
lists the names and their default configurations.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from typing import Any

from ..types import EnvSpec, Learner, LearnerFactory, Mode
from .gradient import EmphaticConfig, EmphaticLearner, GQConfig, GQLearner
from .least_squares import LSTDConfig, LSTDLearner
from .target_network import TargetNetworkConfig, TargetNetworkLearner
from .traces import (
    PerDecisionTraceLearner,
    RBISConfig,
    RBISLearner,
    TraceConfig,
    q_lambda_rule,
    retrace_rule,
    tree_backup_rule,
    truncated_is_rule,
)


def _per_decision(rule: Callable[[float, float, float], float]) -> Callable[[EnvSpec, Mode, Any], Learner]:
    """Bind a trace rule into a learner constructor."""
    return lambda spec, mode, cfg: PerDecisionTraceLearner(spec, mode, cfg, rule)


REFERENCES: dict[str, tuple[Any, Callable[[EnvSpec, Mode, Any], Learner]]] = {
    "q_lambda": (TraceConfig(), _per_decision(q_lambda_rule)),
    "tree_backup": (TraceConfig(), _per_decision(tree_backup_rule)),
    "retrace": (TraceConfig(), _per_decision(retrace_rule)),
    "truncated_is": (TraceConfig(), _per_decision(truncated_is_rule(2.0))),
    "rbis": (RBISConfig(), RBISLearner),
    "gq": (GQConfig(), GQLearner),
    "emphatic": (EmphaticConfig(), EmphaticLearner),
    "lstd": (LSTDConfig(), LSTDLearner),
    "target_network": (TargetNetworkConfig(), TargetNetworkLearner),
}


def reference(name: str, **overrides: Any) -> LearnerFactory:
    """Return a learner factory for a reference with optional setting overrides.

    Args:
        name: A key of ``REFERENCES``.
        **overrides: Fields of that reference's config dataclass.

    Returns:
        A callable ``(spec, mode) -> Learner``.

    Raises:
        KeyError: Unknown reference name.
        TypeError: An override is not a field of the config.
    """
    default, build = REFERENCES[name]
    config = replace(default, **overrides)
    return lambda spec, mode: build(spec, mode, config)
