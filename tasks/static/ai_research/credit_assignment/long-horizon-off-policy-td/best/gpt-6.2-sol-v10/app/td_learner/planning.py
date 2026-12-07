"""Unprojected Bellman solves, with a bounded-work iterative path."""

from __future__ import annotations

import numpy as np
from scipy import sparse
from scipy.sparse.csgraph import reverse_cuthill_mckee
from scipy.sparse.linalg import spsolve


def _direct(kernel: sparse.csr_matrix, reward: np.ndarray) -> np.ndarray | None:
    size = kernel.shape[0]
    order = None
    if size > 256:
        order = reverse_cuthill_mckee(kernel)
        kernel = kernel[order][:, order]
        offsets = kernel.indices - np.repeat(np.arange(size), np.diff(kernel.indptr))
        if np.abs(offsets).max(initial=0) > 64:
            return None
        reward = reward[order]
    result = spsolve(sparse.eye(size, format="csc") - kernel.tocsc(), reward,
                     permc_spec="NATURAL")
    if order is None:
        return result
    value = np.empty_like(result)
    value[order] = result
    return value


def _policy_kernel(continuation: sparse.csr_matrix, policy: np.ndarray) -> sparse.csr_matrix:
    size, actions = policy.shape
    rows = np.repeat(np.arange(size * actions), np.diff(continuation.indptr))
    vals = continuation.data * policy.ravel()[rows]
    use = vals != 0.0
    return sparse.csr_matrix((vals[use], (rows[use] // actions, continuation.indices[use])),
                             shape=(size, size))


def plan(reward: np.ndarray, continuation: sparse.csr_matrix, policy: np.ndarray | None,
         warm: np.ndarray, one_backup: bool = False) -> tuple[np.ndarray, np.ndarray]:
    size, actions = reward.shape
    value = np.zeros(size, dtype=np.float64)
    value[:len(warm)] = warm

    def labels(state_value: np.ndarray) -> np.ndarray:
        return reward + (continuation @ state_value).reshape(reward.shape)

    if policy is not None:
        collapsed_reward = np.sum(policy * reward, axis=1)
        kernel = _policy_kernel(continuation, policy)
        solution = None if one_backup else _direct(kernel, collapsed_reward)
        if solution is None:
            sweeps = 1 if one_backup else min(128, max(8, 4_000_000 // max(1, kernel.nnz)))
            for _ in range(sweeps):
                value = collapsed_reward + kernel @ value
        else:
            value = solution
    elif one_backup:
        value = labels(value).max(axis=1)
    else:
        states = np.arange(size)
        for _ in range(8):
            value = labels(value).max(axis=1)
        for _ in range(6):
            scores = labels(value)
            greedy = scores.argmax(axis=1)
            residual = np.max(np.abs(scores[states, greedy] - value))
            if residual <= 1e-12:
                break
            candidate = _direct(continuation[states * actions + greedy], reward[states, greedy])
            if candidate is None:
                break
            error = np.max(np.abs(labels(candidate).max(axis=1) - candidate))
            if error >= residual:
                break
            value = candidate
    return value, labels(value)
