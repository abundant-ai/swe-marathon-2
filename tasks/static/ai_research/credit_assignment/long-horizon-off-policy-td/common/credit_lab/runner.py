"""Run a learner on an instance and record its learning curve."""

from __future__ import annotations

import time
from dataclasses import dataclass

import numpy as np

from . import exact
from .mdp import Instance
from .sampling import sample_episodes
from .types import EnvSpec, LearnerFactory, Mode

BATCH_EPISODES = 16
DIVERGENCE_LIMIT = 1e6


def divergent(q: np.ndarray, scale: float, *, updated: bool = True) -> bool:
    """Whether values count as divergent.

    Non-finite values always do. After at least one ``update``, so do values
    with ``max |Q|`` above ``DIVERGENCE_LIMIT`` times ``scale``. The initial
    values may be any finite numbers.
    """
    if not np.all(np.isfinite(q)):
        return True
    return updated and float(np.abs(q).max(initial=0.0)) > DIVERGENCE_LIMIT * scale


def value_scale(truth: exact.EvaluationTruth | None, returns: tuple[float, float] | None) -> float:
    """Scale of the true values: ``max(||Q^pi||_mu, 1)`` in evaluation, the largest of 1 and the
    absolute optimal and uniform returns in control."""
    if truth is not None:
        return truth.scale
    assert returns is not None
    return max(1.0, abs(returns[0]), abs(returns[1]))


@dataclass(frozen=True)
class RunResult:
    """A learning curve.

    Attributes:
        steps: ``(n,)`` environment steps consumed at each checkpoint.
        metric: ``(n,)`` excess error (evaluation) or greedy return
            (control) at each checkpoint. ``inf`` or ``nan`` after divergence.
        diverged: True if values became non-finite, or after an update
            exceeded ``DIVERGENCE_LIMIT`` times the value scale (see
            ``divergent``); the run stops there.
        reference_returns: In control, ``(optimal, uniform)`` returns for
            normalization; ``None`` in evaluation.
        seconds: Wall-clock time of the run.
    """

    steps: np.ndarray
    metric: np.ndarray
    diverged: bool
    reference_returns: tuple[float, float] | None
    seconds: float

    def area(self) -> float:
        """Mean of the metric over checkpoints: the area under the curve per checkpoint."""
        return float(np.mean(self.metric))


def env_spec(instance: Instance, seed: int) -> EnvSpec:
    """Build the learner-facing spec for an instance. It reveals no family or parameters."""
    return EnvSpec(num_actions=instance.mdp.num_actions, feature_dim=instance.features.dim,
                   max_active=instance.features.max_active, gamma=instance.gamma, seed=seed)


def run(instance: Instance, factory: LearnerFactory, mode: Mode, step_budget: int, seed: int,
        checkpoints: int = 20) -> RunResult:
    """Train a fresh learner on an instance and evaluate it at checkpoints.

    In evaluation mode, episodes come from ``instance.behavior()`` and record
    the target policy; the metric is ``exact.excess_error`` of the learner's
    values. In control mode, the behavior before each batch is
    ``instance.behavior(greedy(Q))`` for the learner's current values, and the
    metric is the exact expected return of the greedy policy.

    Args:
        instance: The instance.
        factory: Learner factory ``(spec, mode) -> Learner``.
        mode: ``"evaluation"`` or ``"control"``.
        step_budget: Number of environment transitions to generate.
        seed: Seed for the data and the learner's spec.
        checkpoints: Number of evenly spaced evaluation points.

    Returns:
        The learning curve.
    """
    start = time.perf_counter()
    rng = np.random.default_rng(seed)
    learner = factory(env_spec(instance, seed), mode)
    feats = instance.features
    truth = exact.evaluation_truth(instance) if mode == "evaluation" else None
    returns = None
    if mode == "control":
        S, A = instance.mdp.num_states, instance.mdp.num_actions
        returns = (exact.policy_return(instance.mdp, exact.greedy(exact.q_star(instance.mdp, instance.gamma)),
                                       instance.gamma),
                   exact.policy_return(instance.mdp, np.full((S, A), 1.0 / A), instance.gamma))
    scale = value_scale(truth, returns)
    marks = np.linspace(step_budget / checkpoints, step_budget, checkpoints).astype(np.int64)
    steps_done, next_mark = 0, 0
    out_steps, out_metric = [], []
    q = learner.q_values(feats.index, feats.value)
    diverged = divergent(q, scale, updated=False)
    while not diverged and next_mark < checkpoints:
        if mode == "evaluation":
            batch = sample_episodes(instance, instance.behavior(), instance.target, BATCH_EPISODES, rng)
        else:
            batch = sample_episodes(instance, instance.behavior(exact.greedy(q)), None, BATCH_EPISODES, rng)
        learner.update(batch)
        steps_done += sum(ep.length for ep in batch)
        q = learner.q_values(feats.index, feats.value)
        if divergent(q, scale):
            diverged = True
            break
        while next_mark < checkpoints and steps_done >= marks[next_mark]:
            if mode == "evaluation":
                assert truth is not None
                out_metric.append(exact.excess_error(q, truth))
            else:
                out_metric.append(exact.policy_return(instance.mdp, exact.greedy(q), instance.gamma))
            out_steps.append(steps_done)
            next_mark += 1
    if diverged:
        fill = float("inf") if mode == "evaluation" else float("nan")
        out_metric += [fill] * (checkpoints - len(out_metric))
        out_steps += list(marks[len(out_steps):])
    return RunResult(np.asarray(out_steps), np.asarray(out_metric, dtype=float), diverged, returns,
                     time.perf_counter() - start)
