"""Regularize the empirical model and plan without bootstrapping linear predictions."""

from __future__ import annotations

import numpy as np
from scipy import sparse
from scipy.sparse.csgraph import reverse_cuthill_mckee
from scipy.sparse.linalg import spsolve


def rewards(count: np.ndarray, total: np.ndarray, squares: np.ndarray,
            edges: sparse.csr_matrix, actions: int, terminal_total: np.ndarray,
            terminal_squares: np.ndarray, *, pool: bool, denoise: bool, stratify: bool) -> np.ndarray:
    """Estimate rewards conditional on termination, then mix using observed counts."""
    if stratify and (pool or denoise):
        terminal_count = edges[:, 0].toarray().ravel()
        live_count = count - terminal_count
        if np.any((terminal_count > 0) & (live_count > 0)):
            live = edges[:, 1:]
            single = np.flatnonzero(np.diff(live.indptr) == 1)
            terminal = np.flatnonzero(terminal_count)
            successor = live.indices[live.indptr[single]] + 1
            live_reward, terminal_reward = np.split(_regularize(
                np.concatenate((live_count, terminal_count)),
                np.concatenate((total - terminal_total, terminal_total)),
                np.concatenate((squares - terminal_squares, terminal_squares)),
                np.concatenate((single, terminal + count.size)),
                np.concatenate((successor, np.zeros(terminal.size, dtype=np.int32))),
                actions, pool=pool, denoise=denoise), 2)
            return (live_count * live_reward + terminal_count * terminal_reward) / np.maximum(count, 1.0)
    single = np.flatnonzero(np.diff(edges.indptr) == 1)
    successor = edges.indices[edges.indptr[single]]
    return _regularize(count, total, squares, single, successor, actions, pool=pool, denoise=denoise)


def _regularize(count: np.ndarray, total: np.ndarray, squares: np.ndarray,
                single: np.ndarray, successor: np.ndarray, actions: int, *, pool: bool,
                denoise: bool) -> np.ndarray:
    """Pool compatible single-successor means and zero out weak signals."""
    safe_count = np.maximum(count, 1.0)
    mean = total / safe_count
    if not (pool or denoise):
        return mean

    centered = np.maximum(0.0, squares - mean * total)
    residual_df = np.maximum(count - 1.0, 0.0)
    global_variance = centered.sum() / max(1.0, residual_df.sum())
    variance = (centered + 4.0 * global_variance) / (residual_df + 4.0)
    mean_variance = variance / safe_count

    terminal = single[successor == 0]
    if pool and single.size:
        keys = (single // actions) * (count.size + 1) + successor.astype(np.int64)
        _, group = np.unique(keys, return_inverse=True)
        group_count = np.bincount(group, weights=count[single])
        group_mean = np.bincount(group, weights=total[single]) / group_count
        group_var = np.bincount(group, weights=variance[single] * count[single]) / group_count**2
        compatible = np.abs(mean[single] - group_mean[group]) <= 2.5 * np.sqrt(
            mean_variance[single] + group_var[group])
        rows = single[compatible]
        groups = group[compatible]
        mean[rows] = group_mean[groups]
        mean_variance[rows] = group_var[groups]

    if denoise:
        score = np.full(count.size, 2.0 * np.log(2.0 * max(1, np.count_nonzero(count))))
        score[terminal] = 2.0 * np.log(2.0 * max(1, np.unique(terminal // actions).size))
        mean[np.abs(mean) <= np.sqrt(score * mean_variance)] = 0.0
    return mean


def action_model(edges: sparse.csr_matrix, count: np.ndarray, actions: int,
                 policy: np.ndarray, *, impute: bool) -> tuple[sparse.csr_matrix, np.ndarray]:
    """Return discounted action edges and a policy folded through missing rows."""
    kernel = edges[:, 1:].multiply((1.0 / np.maximum(count, 1.0))[:, None]).tocsr()
    if impute:
        grid = count.reshape(-1, actions)
        state_freq = grid / np.maximum(1.0, grid.sum(axis=1, keepdims=True))
        missing = grid == 0
        policy = policy * ~missing + (policy * missing).sum(axis=1, keepdims=True) * state_freq
    return kernel, policy


def policy_system(kernel: sparse.csr_matrix, reward: np.ndarray,
                  policy: np.ndarray) -> tuple[sparse.csr_matrix, np.ndarray]:
    """Compose the action-conditioned model with the state policy."""
    states, actions = policy.shape
    choose = sparse.csr_matrix((policy.ravel(), np.arange(states * actions, dtype=np.int32),
                                np.arange(states + 1, dtype=np.int32) * actions),
                               shape=(states, states * actions))
    choose.eliminate_zeros()
    return (choose @ kernel), (choose @ reward)


def _factor(system: sparse.csr_matrix, rhs: np.ndarray) -> np.ndarray | None:
    """Factor a small system or one with a narrow band after graph reordering."""
    if rhs.size <= 768:
        return spsolve(system.tocsc(), rhs, use_umfpack=False)
    order = reverse_cuthill_mckee(system)
    reordered = system[order, :][:, order].tocsc()
    col = np.repeat(np.arange(rhs.size, dtype=np.int32), np.diff(reordered.indptr))
    if np.max(np.abs(reordered.indices - col), initial=0) > 32:
        return None
    values = np.empty_like(rhs)
    values[order] = spsolve(reordered, rhs[order], permc_spec="NATURAL", use_umfpack=False)
    return values


def plan(kernel: sparse.csr_matrix, rhs: np.ndarray, warm: np.ndarray, *,
         sweeps: int, factor: bool) -> np.ndarray:
    """Evaluate the empirical policy, using a bounded-work fallback for wide graphs."""
    if not np.any(rhs) and (factor or not np.any(warm)):
        return np.zeros_like(rhs)
    if factor:
        system = sparse.eye(rhs.size, format="csr") - kernel
        solution = _factor(system, rhs)
        if solution is not None and np.isfinite(solution).all():
            if np.max(np.abs(system @ solution - rhs)) <= 1e-10 * (1 + np.max(np.abs(rhs))):
                return solution
    for _ in range(sweeps):
        warm = rhs + kernel @ warm
    return warm


def action_values(kernel: sparse.csr_matrix, reward: np.ndarray, values: np.ndarray,
                  count: np.ndarray, actions: int, *, impute: bool) -> np.ndarray:
    """Back up a state value once; the imputation agrees with action_model."""
    target = reward + kernel @ values
    if impute:
        grid = count.reshape(-1, actions)
        table = target.reshape(-1, actions)
        mean = np.sum(grid * table, axis=1, keepdims=True) / np.maximum(
            1.0, grid.sum(axis=1, keepdims=True))
        target = np.where(grid > 0, table, mean).ravel()
    return target
