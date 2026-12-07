"""Two finite-MDP families built for this study and never used in meta-training.

- ``slow_chain``: a chain where one action advances and the other usually stays; the end pays 1.
- ``noisy_tree``: a layered tree where only one leaf pays, with Gaussian reward noise on every step.
"""

from __future__ import annotations

import numpy as np
from rulelab.mdp import Instance, from_dense


def slow_chain(n: int = 120, gamma: float = 0.995, epsilon: float = 0.5, seed: int = 0) -> Instance:
    """A chain of ``n`` states; action 0 advances, action 1 advances with probability 0.3; leaving the end pays 1."""
    rng = np.random.default_rng(seed)
    S, A = n, 2
    P = np.zeros((S, A, S + 1))
    R = np.zeros((S, A, S + 1))
    for s in range(S):
        P[s, 0, s + 1 if s + 1 < S else S] = 1.0
        P[s, 1, min(s + 1, S - 1) if s + 1 < S else S] = 0.3
        P[s, 1, s] += 0.7
    R[S - 1, :, S] = 1.0
    mdp = from_dense(P, R, gamma, start=np.eye(S)[0], noise=0.3, name="slow_chain")
    target = np.tile([0.9, 0.1], (S, 1))
    base = rng.dirichlet(np.ones(A), size=S)
    return Instance(mdp, target, base, epsilon, "slow_chain", {"n": n})


def noisy_tree(depth: int = 8, gamma: float = 0.99, epsilon: float = 0.5, seed: int = 0) -> Instance:
    """A layered MDP of ``depth`` layers of 4 states and 3 actions; one terminal pair pays 1."""
    rng = np.random.default_rng(seed)
    W, A = 4, 3
    S = depth * W
    P = np.zeros((S, A, S + 1))
    R = np.zeros((S, A, S + 1))
    for s in range(S):
        layer = s // W
        for a in range(A):
            if layer == depth - 1:
                P[s, a, S] = 1.0
            else:
                P[s, a, (layer + 1) * W + rng.integers(W)] = 1.0
    R[S - 1, 0, S] = 1.0
    mdp = from_dense(P, R, gamma, start=np.eye(S)[0], noise=0.3, name="noisy_tree")
    target = rng.dirichlet(np.full(A, 0.5), size=S)
    base = rng.dirichlet(np.ones(A), size=S)
    return Instance(mdp, target, base, epsilon, "noisy_tree", {"depth": depth})


HELDOUT = {"slow_chain n=120": lambda: slow_chain(), "noisy_tree depth=8": lambda: noisy_tree()}
