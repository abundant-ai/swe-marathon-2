"""Reference learners, all written against the ``TeamLearner`` interface.

``make_reference(name, spec, mode, **overrides)`` builds one; ``REFERENCES``
maps every name to its default configuration and ``CONTROL_REFERENCES``
lists the names that have a policy. Overrides replace configuration fields,
for example ``alpha``, ``lam``, or ``beta`` when tuning.

| Name | Critic | Targets | Credit | Policy |
| --- | --- | --- | --- | --- |
| ``iql`` | independent Q_i(o_i, a_i) | one-step | Q_i(a_i) − E Q_i | greedy |
| ``iac`` | independent Q_i(o_i, a_i) | TD(λ) | Q_i(a_i) − E Q_i | softmax, own advantage |
| ``difference_rewards`` | pairwise, plus an immediate-reward model | Retrace(λ) per agent | aristocrat difference of r̂ | softmax, difference reward |
| ``coma`` | joint Q(s, a) | TD(λ) | exact from critic | softmax, counterfactual |
| ``vdn`` | Σ_i q_i(o_i, a_i) | one-step | exact from critic | greedy |
| ``qmix`` | monotone mixing of q_i | one-step | exact from critic | greedy |
| ``qplex`` | duplex dueling mixing of q_i | one-step | exact from critic | greedy |
| ``shapley_critic`` | pairwise coordination graph | one-step | exact Shapley of critic | softmax, Shapley |
| ``stas`` | agent-additive, on decomposed rewards | TD(λ) | exact from critic | softmax, Shapley |
| ``tar2`` | pairwise, on decomposed rewards | TD(λ) | exact from critic | softmax, Shapley |
| ``retrace`` | joint | Retrace(λ), joint ratio | exact from critic | none |
| ``retrace_agent`` | joint | Retrace(λ), per-agent ratios | exact from critic | none |
| ``tree_backup`` | joint | Tree-backup(λ) | exact from critic | none |
| ``rbis`` | joint | RBIS, joint ratio | exact from critic | none |
| ``rbis_agent`` | joint | RBIS, per-agent ratios | exact from critic | none |

The joint critic needs ``state_dim · A**N`` weights and refuses instances
above twenty million; the duplex mixer supports at most 4,096 joint actions.
"""

from __future__ import annotations

from dataclasses import replace

from coop_lab.references.learner import ReferenceConfig, ReferenceLearner
from coop_lab.types import GameSpec, Mode

REFERENCES: dict[str, ReferenceConfig] = {
    "iql": ReferenceConfig("independent", "td0", actor="greedy"),
    "iac": ReferenceConfig("independent", "lambda", lam=0.8, actor="softmax", actor_credit="advantage"),
    "difference_rewards": ReferenceConfig("pairwise", "retrace_agent", lam=0.8, actor="softmax",
                                          actor_credit="difference", difference_readout=True),
    "coma": ReferenceConfig("joint", "lambda", lam=0.8, actor="softmax", actor_credit="counterfactual"),
    "vdn": ReferenceConfig("vdn", "td0", actor="greedy"),
    "qmix": ReferenceConfig("qmix", "td0", actor="greedy"),
    "qplex": ReferenceConfig("qplex", "td0", actor="greedy"),
    "shapley_critic": ReferenceConfig("pairwise", "td0", actor="softmax", actor_credit="shapley"),
    "stas": ReferenceConfig("additive", "lambda", lam=0.8, reward="decomposed_additive", actor="softmax",
                            actor_credit="shapley"),
    "tar2": ReferenceConfig("pairwise", "lambda", lam=0.8, reward="decomposed_pairwise", actor="softmax",
                            actor_credit="shapley"),
    "retrace": ReferenceConfig("joint", "retrace", lam=0.9),
    "retrace_agent": ReferenceConfig("joint", "retrace_agent", lam=0.9),
    "tree_backup": ReferenceConfig("joint", "tree_backup", lam=0.9),
    "rbis": ReferenceConfig("joint", "rbis", lam=0.9),
    "rbis_agent": ReferenceConfig("joint", "rbis_agent", lam=0.9),
}
CONTROL_REFERENCES = tuple(name for name, cfg in REFERENCES.items() if cfg.actor != "none")


def make_reference(name: str, spec: GameSpec, mode: Mode, **overrides) -> ReferenceLearner:
    """Build reference ``name`` for an instance.

    Args:
        name: A key of ``REFERENCES``.
        spec: The instance's ``GameSpec``.
        mode: ``"evaluation"`` or ``"control"``.
        **overrides: ``ReferenceConfig`` fields to change, e.g. ``alpha=0.2``.

    Raises:
        ValueError: Unknown name, or a configuration that cannot serve this spec or mode.
    """
    if name not in REFERENCES:
        raise ValueError(f"unknown reference {name!r}")
    return ReferenceLearner(spec, mode, replace(REFERENCES[name], **overrides))
