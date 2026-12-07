"""Evaluation helpers: learning-curve areas on families, and exact bias and modulus on small MDPs."""

from __future__ import annotations

from collections.abc import Callable

import numpy as np
from rulelab import envs, exact, learner
from rulelab.mdp import FiniteMDP, from_dense
from rulelab.types import TargetRule

RuleFn = Callable


def small_instance(rng: np.random.Generator, gamma: float, layers: int = 3, width: int = 2, actions: int = 2,
                   epsilon: float | None = None, end: float = 0.0) -> tuple[FiniteMDP, np.ndarray, np.ndarray]:
    """A random acyclic layered MDP with a target policy and an epsilon-soft behavior policy.

    Every pair outside the last layer terminates with probability ``end``; the last layer always terminates.
    """
    S, A = layers * width, actions
    P = np.zeros((S, A, S + 1))
    R = np.zeros((S, A, S + 1))
    for s in range(S):
        layer = s // width
        for a in range(A):
            if layer == layers - 1:
                P[s, a, S] = 1.0
            else:
                nxt = (layer + 1) * width + rng.choice(width, size=min(2, width), replace=False)
                P[s, a, nxt] = rng.dirichlet(np.ones(len(nxt))) * (1 - end)
                P[s, a, S] = end
            R[s, a] = rng.uniform(-1, 1, size=S + 1)
    mdp = from_dense(P, R, gamma, name="small")
    pi = rng.dirichlet(np.full(A, 0.5), size=S)
    eps = float(rng.uniform(0.05, 0.6)) if epsilon is None else epsilon
    base = rng.dirichlet(np.ones(A), size=S)
    mu = (1 - eps) * pi + eps * base
    return mdp, pi, mu


def linear_map(rule: RuleFn, paths: exact.PathSet, shape: tuple[int, int], pi: np.ndarray,
               mu: np.ndarray) -> np.ndarray:
    """The matrix M with T_R Q = M vec(Q) + b, for a rule that is affine in Q (evaluation mode)."""
    S, A = shape
    zero = exact.expected_operator(rule, paths, np.zeros(shape), pi, mu).value.ravel()
    cols = []
    for i in range(S * A):
        e = np.zeros(S * A)
        e[i] = 1.0
        cols.append(exact.expected_operator(rule, paths, e.reshape(shape), pi, mu).value.ravel() - zero)
    return np.stack(cols, axis=1)


def modulus(rule: RuleFn, mdp: FiniteMDP, pi: np.ndarray, mu: np.ndarray) -> tuple[float, float]:
    """Exact (fixed-point residual, sup-norm Lipschitz constant) in evaluation mode."""
    paths = exact.enumerate_paths(mdp)
    residual, _ = exact.fixed_point_residual(rule, paths, exact.q_pi(mdp, pi), "evaluation", pi=pi, mu=mu)
    M = linear_map(rule, paths, (mdp.num_states, mdp.num_actions), pi, mu)
    return residual, float(np.abs(M).sum(axis=1).max())


def area(rule: TargetRule, family: str, params: dict, budget: int, seeds: tuple[int, ...],
         mode: str = "evaluation") -> tuple[float, float]:
    """Mean and standard error of the error area (or, in control, the normalized greedy return)."""
    inst = envs.make(family, **params)
    truth = exact.truth(inst, mode)
    values = []
    for s in seeds:
        res = learner.run(inst, rule, mode, budget, s, reference=truth)
        values.append(learner.normalized_return(res.greedy_return, truth) if mode == "control" else res.area)
    values = np.asarray(values)
    return float(values.mean()), float(values.std(ddof=1) / np.sqrt(len(values))) if len(values) > 1 else 0.0
