"""Vectorised driver for the BAL-TD learner.

Bookkeeping only: the sparse/dense eligibility trace, the incremental
normal-equation accumulation, and the batched solve for ``theta``.  All
numerics match :mod:`td_learner.algorithm`.

Two accumulation paths are used, chosen by the feature dimension ``d`` alone:

* **factor path** (small ``d``): the batch's trace matrix ``E`` and target
  matrix ``G`` are built and ``A += E^T G`` is one ``GEMM``; this is the fast
  path for the reference workload.
* **column path** (large ``d``): each step updates a running sparse ``A`` with
  the outer product of the trace and the TD feature difference.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Literal

import numpy as np
import scipy.sparse as sp
import scipy.sparse.linalg as spla

from credit_lab.types import EnvSpec, Episode, sparse_dot

from .algorithm import retrace_coeff
from .config import LearnerConfig

# Feature dimension below which the GEMM factor path is used.
FACTOR_MAX_DIM = 512


def _greedy(q: np.ndarray, tie_tol: float = 1e-12) -> np.ndarray:
    """Greedy policy with uniform tie breaking, shape ``(..., A)``."""
    best = q >= q.max(axis=-1, keepdims=True) - tie_tol
    return best / best.sum(axis=-1, keepdims=True)


class LSTDLambdaLearner:
    """Off-policy LSTD(lambda) with a bounded trace and target-synced ratios."""

    def __init__(self, spec: EnvSpec, mode: Literal["evaluation", "control"],
                 config: LearnerConfig | None = None) -> None:
        if config is None:
            from .config import config_for
            config = config_for(spec, mode)
        self.feature_dim = int(spec.feature_dim)
        self.num_actions = int(spec.num_actions)
        self.gamma = float(spec.gamma)
        self.mode = mode
        self.config = config
        self.theta = np.zeros(self.feature_dim, dtype=np.float64)
        self.target_theta = np.zeros(self.feature_dim, dtype=np.float64)
        self.rhs = np.zeros(self.feature_dim, dtype=np.float64)
        self.matrix = None            # dense ndarray or scipy CSR, or None
        self.count = 0
        self.batches = 0

    # -- value function ------------------------------------------------------
    def q_values(self, feature_index: np.ndarray, feature_value: np.ndarray) -> np.ndarray:
        """Return ``phi . theta`` for sparse features of shape ``(..., A, k)``."""
        return np.asarray(sparse_dot(feature_index, feature_value, self.theta), dtype=np.float64)

    # -- learning ------------------------------------------------------------
    def update(self, episodes: Sequence[Episode]) -> None:
        """Accumulate the batch's normal equations and re-solve for ``theta``."""
        if self.batches % self.config.sync == 0:
            self.target_theta = self.theta.copy()
        if self.feature_dim <= self.config.factor_max_dim:
            self._update_factor(episodes)
        else:
            self._update_column(episodes)
        self._solve()
        self.batches += 1

    # -- helpers -------------------------------------------------------------
    def _target_policy(self, ep: Episode, t: int, q_row: np.ndarray) -> np.ndarray:
        if self.mode == "evaluation":
            assert ep.target_probs is not None
            return ep.target_probs[t]
        return _greedy(q_row)

    def _expected_row(self, ep: Episode, t: int, probs: np.ndarray) -> np.ndarray:
        """Dense ``phi_bar = sum_a pi(a) phi(x_t, a)`` as a ``(d,)`` vector."""
        row = np.zeros(self.feature_dim)
        np.add.at(row, ep.feature_index[t].reshape(-1),
                  (ep.feature_value[t] * probs[:, None]).reshape(-1))
        return row

    # -- factor path ---------------------------------------------------------
    def _update_factor(self, episodes: Sequence[Episode]) -> None:
        cfg = self.config
        d = self.feature_dim
        tt = self.target_theta
        E_parts, G_parts, r_parts = [], [], []
        for ep in episodes:
            T = ep.length
            if self.mode == "control":
                q_all = sparse_dot(ep.feature_index, ep.feature_value, tt)
                pi_curr = _greedy(q_all)
            else:
                q_all, pi_curr = None, None
            E = np.zeros((T, d))
            G = np.zeros((T, d))
            trace = np.zeros(d)
            rewards = np.zeros(T)
            for t in range(T):
                a = int(ep.actions[t])
                pi_t = pi_curr[t] if pi_curr is not None else self._target_policy(ep, t, None)
                pi_next = (pi_curr[t + 1] if pi_curr is not None
                           else self._target_policy(ep, t + 1, None))
                if t > 0:
                    rho = float(pi_t[a]) / float(ep.behavior_probs[t, a])
                    decay = float(ep.discounts[t - 1]) * retrace_coeff(cfg.lam, rho, cfg.retrace)
                    trace *= decay
                trace[ep.feature_index[t, a]] += ep.feature_value[t, a]
                E[t] = trace
                g = -float(ep.discounts[t]) * self._expected_row(ep, t + 1, pi_next)
                g[ep.feature_index[t, a]] += ep.feature_value[t, a]
                G[t] = g
                rewards[t] = float(ep.rewards[t])
                self.count += 1
            E_parts.append(E)
            G_parts.append(G)
            r_parts.append(rewards)
        E = np.concatenate(E_parts, 0)
        G = np.concatenate(G_parts, 0)
        r = np.concatenate(r_parts, 0)
        B = E.T @ G
        self.matrix = B if self.matrix is None else self.matrix + B
        self.rhs += E.T @ r

    # -- column path ---------------------------------------------------------
    def _update_column(self, episodes: Sequence[Episode]) -> None:
        """Accumulate sparsely, compressing each episode's terms to CSR.

        Raw COO lists are held only for one episode at a time and folded into
        the running sparse matrix before moving on, which bounds peak memory by
        the size of the running normal-equation matrix plus one episode of
        terms.
        """
        cfg = self.config
        for ep in episodes:
            rows: list[np.ndarray] = []
            cols: list[np.ndarray] = []
            vals: list[np.ndarray] = []
            ts = np.zeros(0, dtype=np.int64)
            tvals = np.zeros(0, dtype=np.float64)
            if self.mode == "control":
                q_all = sparse_dot(ep.feature_index, ep.feature_value, self.target_theta)
                pi_curr = _greedy(q_all)
            else:
                q_all, pi_curr = None, None
            for t in range(ep.length):
                a = int(ep.actions[t])
                pi_t = pi_curr[t] if pi_curr is not None else self._target_policy(ep, t, None)
                pi_next = (pi_curr[t + 1] if pi_curr is not None
                           else self._target_policy(ep, t + 1, None))
                if t > 0 and ts.shape[0]:
                    rho = float(pi_t[a]) / float(ep.behavior_probs[t, a])
                    decay = float(ep.discounts[t - 1]) * retrace_coeff(cfg.lam, rho, cfg.retrace)
                    tvals = tvals * decay
                    mx = float(np.abs(tvals).max(initial=0.0))
                    if mx > 0.0:
                        keep = np.abs(tvals) > cfg.trace_prune * mx
                        if not keep.all():
                            ts, tvals = ts[keep], tvals[keep]
                    if ts.shape[0] > cfg.max_trace_slots:
                        o = np.argpartition(-np.abs(tvals), cfg.max_trace_slots)[: cfg.max_trace_slots]
                        ts, tvals = ts[o], tvals[o]
                ts, tvals = _add_slots(ts, tvals, ep.feature_index[t, a], ep.feature_value[t, a])
                n1 = ts.shape[0]
                phi_i = ep.feature_index[t, a]
                phi_v = ep.feature_value[t, a]
                n3 = phi_i.shape[0]
                next_i = ep.feature_index[t + 1].reshape(-1)
                next_v = (ep.feature_value[t + 1] * pi_next[:, None]).reshape(-1)
                n2 = next_i.shape[0]
                rows.append(np.repeat(ts, n3))
                cols.append(np.tile(phi_i, n1))
                vals.append(np.repeat(tvals, n3) * np.tile(phi_v, n1))
                rows.append(np.repeat(ts, n2))
                cols.append(np.tile(next_i, n1))
                vals.append(-float(ep.discounts[t]) * np.repeat(tvals, n2) * np.tile(next_v, n1))
                np.add.at(self.rhs, ts, tvals * float(ep.rewards[t]))
                self.count += 1
            if rows:
                self.matrix = _accumulate_sparse(
                    self.matrix, np.concatenate(rows), np.concatenate(cols),
                    np.concatenate(vals), self.feature_dim)

    # -- solve ---------------------------------------------------------------
    def _solve(self) -> None:
        d = self.feature_dim
        n = max(self.count, 1)
        if self.matrix is None:
            return
        if isinstance(self.matrix, np.ndarray):
            diag = float(np.mean(np.diag(self.matrix))) if d else 1.0
            base = sp.csc_matrix(self.matrix)
        else:
            diag = float(self.matrix.diagonal().mean()) if self.matrix.nnz else 1.0
            base = self.matrix.tocsc()
        ridge = self.config.ridge * max(abs(diag), 1e-300) * n
        if self.config.semi_gradient_alpha:
            # ablation: a semi-gradient step instead of a solve
            grad = self.rhs - base @ self.theta
            self.theta = self.theta + self.config.semi_gradient_alpha * grad / n
            return
        system = (base + ridge * sp.identity(d, format="csc")).tocsc()
        try:
            self.theta = np.asarray(spla.spsolve(system, self.rhs), dtype=np.float64)
        except Exception:
            self.theta = self._cg(system)
        if not np.all(np.isfinite(self.theta)):
            self.theta = self._cg(system)

    def _cg(self, system) -> np.ndarray:
        d = self.feature_dim
        try:
            out = spla.cg(system, self.rhs, maxiter=self.config.cg_iters, rtol=self.config.cg_tol)[0]
            out = np.asarray(out, dtype=np.float64)
            if np.all(np.isfinite(out)):
                return out
        except Exception:
            pass
        return self.theta.copy()


def _add_slots(ts: np.ndarray, tvals: np.ndarray, idx: np.ndarray, val: np.ndarray):
    """Add feature slots to a sparse trace, summing duplicate indices lazily."""
    all_i = np.concatenate([ts, idx])
    all_v = np.concatenate([tvals, val])
    return all_i, all_v


def _accumulate_sparse(matrix, rows, cols, vals, d):
    """Add one episode's COO terms to a running sparse matrix."""
    B = sp.coo_matrix((vals, (rows, cols)), shape=(d, d)).tocsr()
    B.sum_duplicates()
    if matrix is None:
        return B
    return (matrix + B).tocsr()
