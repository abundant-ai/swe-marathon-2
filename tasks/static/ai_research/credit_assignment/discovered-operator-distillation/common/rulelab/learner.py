"""The fixed tabular learner.

A run applies one target rule to one instance. Q starts at zero. Each
iteration samples ``BATCH_EPISODES`` episodes with the behavior policy,
computes the step inputs with Q frozen, calls the rule once on the batch, and
then moves every visited pair toward the w-weighted mean of its targets in
the batch:

    Q(x, a) <- Q(x, a) + alpha_k * (sum w G / sum w - Q(x, a)),   alpha_k = (1 + k)^(-STEP_EXPONENT)

where k counts the earlier updates of that pair. A pair whose weights in the
batch sum to 0 is not updated and its count does not advance. The run stops
after the batch in which the number of environment steps reaches the budget.

In evaluation mode pi is the instance's target policy and mu its behavior
policy. In control mode pi is greedy with respect to the current Q (ties split
evenly) and mu is the epsilon-soft mixture of it with the instance's
exploration distribution.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

from .exact import Truth, policy_return, relative_error, truth as exact_truth
from .mdp import Instance, Mode, greedy
from .sampling import sample_episodes, step_inputs
from .types import StepInputs, TargetRule

BATCH_EPISODES = 16
STEP_EXPONENT = 0.6
WEIGHT_TOLERANCE = 1e-12


class RuleOutputError(ValueError):
    """A rule returned outputs that break the target-rule contract."""


def check_outputs(G: object, w: object, steps: StepInputs) -> tuple[np.ndarray, np.ndarray]:
    """Validate a rule's ``(G, w)`` for a batch and return them as float64 arrays.

    Raises:
        RuleOutputError: Wrong type or shape, non-finite values on real steps,
            or weights outside [0, 1].
    """
    if not isinstance(G, np.ndarray) or not isinstance(w, np.ndarray):
        raise RuleOutputError("targets must return two NumPy arrays")
    if G.shape != steps.shape or w.shape != steps.shape:
        raise RuleOutputError(f"targets returned shapes {G.shape} and {w.shape}, expected {steps.shape}")
    G = G.astype(np.float64, copy=False)
    w = w.astype(np.float64, copy=False)
    mask = steps.mask
    if not (np.all(np.isfinite(G[mask])) and np.all(np.isfinite(w[mask]))):
        raise RuleOutputError("targets returned non-finite values")
    if np.any(w[mask] < -WEIGHT_TOLERANCE) or np.any(w[mask] > 1 + WEIGHT_TOLERANCE):
        raise RuleOutputError("weights must lie in [0, 1]")
    return G, np.clip(w, 0.0, 1.0)


def apply_update(Q: np.ndarray, counts: np.ndarray, states: np.ndarray, actions: np.ndarray, mask: np.ndarray,
                 G: np.ndarray, w: np.ndarray) -> None:
    """Move each visited pair toward the w-weighted mean of its targets; updates ``Q`` and ``counts`` in place.

    Args:
        Q: ``(S, A)`` table.
        counts: ``(S, A)`` int64 number of earlier updates per pair.
        states, actions: ``(B, T)`` int arrays of the visited pairs.
        mask: ``(B, T)`` real steps.
        G, w: ``(B, T)`` targets and weights.
    """
    S, A = Q.shape
    flat = (states * A + actions)[mask]
    W = np.bincount(flat, weights=w[mask], minlength=S * A)
    WG = np.bincount(flat, weights=(w * G)[mask], minlength=S * A)
    hit = W > 0
    q = Q.reshape(-1)
    c = counts.reshape(-1)
    alpha = (1.0 + c[hit]) ** (-STEP_EXPONENT)
    q[hit] += alpha * (WG[hit] / W[hit] - q[hit])
    c[hit] += 1


@dataclass(frozen=True)
class RunResult:
    """One learner run.

    Attributes:
        steps: Cumulative environment steps after each batch, with 0 first.
        error: Relative error ||Q - Q_ref||_mu / ||Q_ref||_mu at those points
            (Q_ref = Q^pi in evaluation, Q* in control).
        area: Area under the error curve divided by the total steps: the sum over
            batches of (error before the batch) x (steps in the batch), over all steps.
        q: Final table.
        greedy_return: In control, the return of the greedy policy of the final Q; NaN in evaluation.
    """

    steps: np.ndarray
    error: np.ndarray
    area: float
    q: np.ndarray
    greedy_return: float


Observer = Callable[[int, StepInputs, np.ndarray, np.ndarray], None]


def run(instance: Instance, rule: TargetRule, mode: Mode, step_budget: int, seed: int,
        reference: Truth | None = None, observer: Observer | None = None) -> RunResult:
    """Train a fresh table with ``rule`` on ``instance`` for ``step_budget`` environment steps.

    Args:
        instance: Problem instance.
        rule: Target rule; called once per batch.
        mode: ``"evaluation"`` or ``"control"``.
        step_budget: Number of environment steps; the last batch may pass it.
        seed: Seed of the episode sampler.
        reference: Precomputed ``exact.truth(instance, mode)``; computed when omitted.
        observer: Called after each rule call with (batch index, step inputs, G, w).

    Returns:
        The learning curve and final table.

    Raises:
        RuleOutputError: The rule broke its output contract.
    """
    mdp = instance.mdp
    ref = reference if reference is not None else exact_truth(instance, mode)
    rng = np.random.default_rng(seed)
    Q = np.zeros((mdp.num_states, mdp.num_actions))
    counts = np.zeros(Q.shape, dtype=np.int64)
    steps, errors = [0], [relative_error(Q, ref.q, ref.d)]
    total, k = 0, 0
    while total < step_budget:
        pi = instance.policy(Q, mode)
        mu = instance.behavior(Q, mode)
        batch = sample_episodes(mdp, mu, BATCH_EPISODES, rng)
        inputs = step_inputs(batch, Q, pi, mu)
        G, w = check_outputs(*rule.targets(inputs), inputs)
        if observer is not None:
            observer(k, inputs, G, w)
        T = inputs.shape[1]
        apply_update(Q, counts, np.where(inputs.mask, batch.states[:, :T], 0), np.where(inputs.mask, batch.actions, 0),
                     inputs.mask, G, w)
        total += batch.num_steps
        k += 1
        steps.append(total)
        errors.append(relative_error(Q, ref.q, ref.d))
    s, e = np.asarray(steps, dtype=np.float64), np.asarray(errors)
    area = float((e[:-1] * np.diff(s)).sum() / s[-1]) if s[-1] > 0 else float(e[0])
    ret = policy_return(mdp, greedy(Q)) if mode == "control" else float("nan")
    return RunResult(s, e, area, Q, ret)


def normalized_return(value: float, reference: Truth) -> float:
    """(J - J_uniform) / (J* - J_uniform): 0 for the uniform policy, 1 for an optimal one."""
    gap = reference.optimal_return - reference.uniform_return
    return float((value - reference.uniform_return) / gap) if abs(gap) > 1e-12 else 1.0
