"""Find features driven by an exogenous process: predictable, but irrelevant to reward and value.

A feature index j is *relevant* if its value is associated with the reward, or with the next
step's value of a relevant feature. Exogenous features follow a process that is independent of
the state, the actions and the rewards, so they have no such association, while they are
strongly associated with their own future values.

Statistics, accumulated incrementally, for every feature row of an action label a:

- reward association: sum_t x_j(t) (r_t - mean r), for each feature j;
- one-step association: sum_t x_j(t) (x'_z(t+1) - mean x'_z), for each pair (j, z) seen in the
  same action's rows of consecutive steps. Only steps whose discount is nonzero count, in the sum
  and in the mean; a step that ends the episode has no next row. Centering over all steps instead
  would give every index that is rare just before termination a small but real association
  with every other index, exogenous ones included.

Steps in one episode are dependent, and both the state and an exogenous process can change
slowly, which inflates naive per-step variances by an unknown factor. The variances are
therefore estimated across clusters: consecutive blocks of ``BLOCK`` steps of one episode, whose
sums are nearly independent once both processes mix within a block. Each sum's z-statistic is
its total over its cluster-sum standard deviation.

Significance: |z| above max(6, sqrt(2 log(tests * clusters))), where tests counts the statistics
compared and clusters the variance clusters seen so far. The threshold grows like sqrt(log n), so
on a fixed problem a statistic whose population value is zero (size O(sqrt(log log n))) is
eventually below it, and one whose value is not zero (size of order sqrt(n)) eventually above it.

Decision (``decide``): the significant one-step associations form an undirected graph on feature
indices. Each connected component that contains a reward-associated feature is relevant; if no
feature is reward-associated yet, the largest component is. Every other component is dropped.
Indices with no significant association are kept: too little evidence to drop them.
"""

from __future__ import annotations

import numpy as np
from scipy import sparse
from scipy.sparse.csgraph import connected_components

BLOCK = 100  # steps per variance cluster
Z_FLOOR = 6.0  # smallest association threshold
MAX_SLOTS = 24  # the detector is off for denser rows (cost grows with the square of the slots)
CONSOLIDATE = 64  # merge buffered pair sums after this many batches


class Detector:
    """Incremental cluster-robust association statistics and the exogenous-feature decision."""

    def __init__(self, dim: int, actions: int, slots: int):
        self.dim, self.actions = dim, actions
        self.enabled = slots <= MAX_SLOTS
        self.steps = 0
        self.clusters = 0
        self.live_steps = 0.0
        self.reward_total = 0.0
        # reward association, per feature: sums over clusters of a = sum x r, b = sum x, and products
        self.ra = np.zeros(dim)
        self.rb = np.zeros(dim)
        self.raa = np.zeros(dim)
        self.rab = np.zeros(dim)
        self.rbb = np.zeros(dim)
        # one-step association: per pair, sum of S, S^2 and S * c_j over clusters; per feature,
        # the total and squared cluster sums c_j of x_j(t), and the total of x_z(t+1)
        self.pairs: sparse.csr_matrix | None = None
        self.pairs_sq: sparse.csr_matrix | None = None
        self.pairs_c: sparse.csr_matrix | None = None
        self.buffer: list[tuple[np.ndarray, ...]] = []
        self.c_total = np.zeros(dim)
        self.c_square = np.zeros(dim)
        self.next_total = np.zeros(dim)

    def _rows(self, index: np.ndarray, value: np.ndarray, action: int) -> sparse.csr_matrix:
        """Sparse (T, dim) matrix of one action label's feature rows."""
        T, k = index.shape[0], index.shape[2]
        rows = np.repeat(np.arange(T), k)
        out = sparse.csr_matrix((value[:, action].reshape(-1), (rows, index[:, action].reshape(-1).astype(np.int64))),
                                shape=(T, self.dim))
        out.sum_duplicates()
        out.eliminate_zeros()
        return out

    def add(self, episodes) -> None:
        if not self.enabled:
            return
        for episode in episodes:
            T = episode.length
            if not T:
                continue
            live = (episode.discounts > 0).astype(np.float64)
            rewards = episode.rewards
            clusters = np.arange(T) // BLOCK
            count = int(clusters[-1]) + 1
            self.clusters += count
            member = sparse.csr_matrix((np.ones(T), (clusters, np.arange(T))), shape=(count, T))
            self.steps += T
            self.live_steps += float(live.sum())
            self.reward_total += float(rewards.sum())
            for action in range(self.actions):
                now = self._rows(episode.feature_index[:T], episode.feature_value[:T], action)
                nxt = sparse.diags(live) @ self._rows(episode.feature_index[1:], episode.feature_value[1:], action)
                a = (member @ sparse.diags(rewards) @ now).toarray()
                b = (member @ now).toarray()
                c = (member @ sparse.diags(live) @ now).toarray()  # cluster sums over live steps
                self.ra += a.sum(axis=0)
                self.rb += b.sum(axis=0)
                self.raa += (a * a).sum(axis=0)
                self.rab += (a * b).sum(axis=0)
                self.rbb += (b * b).sum(axis=0)
                self.c_total += c.sum(axis=0)
                self.c_square += (c * c).sum(axis=0)
                self.next_total += np.asarray(nxt.sum(axis=0)).ravel()
                for cluster in range(count):
                    lo, hi = cluster * BLOCK, min(T, (cluster + 1) * BLOCK)
                    moment = (now[lo:hi].T @ nxt[lo:hi]).tocoo()
                    if moment.nnz:
                        self.buffer.append((moment.row, moment.col, moment.data, c[cluster][moment.row]))
        if len(self.buffer) >= CONSOLIDATE * max(1, self.actions):
            self._consolidate()

    def _consolidate(self) -> None:
        if not self.buffer:
            return
        row = np.concatenate([part[0] for part in self.buffer])
        col = np.concatenate([part[1] for part in self.buffer])
        value = np.concatenate([part[2] for part in self.buffer])
        cluster_sum = np.concatenate([part[3] for part in self.buffer])
        self.buffer = []
        shape = (self.dim, self.dim)
        add = [sparse.csr_matrix((v, (row, col)), shape=shape) for v in (value, value * value, value * cluster_sum)]
        if self.pairs is None:
            self.pairs, self.pairs_sq, self.pairs_c = add
        else:
            self.pairs, self.pairs_sq, self.pairs_c = (self.pairs + add[0], self.pairs_sq + add[1],
                                                       self.pairs_c + add[2])

    def decide(self) -> np.ndarray:
        """Sorted feature indices judged exogenous."""
        if not self.enabled or not self.steps:
            return np.empty(0, dtype=np.int64)
        self._consolidate()
        if self.pairs is None:
            return np.empty(0, dtype=np.int64)
        mean_reward = self.reward_total / self.steps
        numerator = self.ra - mean_reward * self.rb
        variance = self.raa - 2.0 * mean_reward * self.rab + mean_reward**2 * self.rbb
        z_reward = np.divide(numerator, np.sqrt(np.maximum(variance, 0.0)), out=np.zeros(self.dim),
                             where=variance > 0.0)
        pairs = self.pairs.tocoo()
        tests = self.dim + pairs.nnz
        threshold = max(Z_FLOOR, float(np.sqrt(2.0 * np.log(max(2.0, tests * max(1, self.clusters))))))
        rewarded = np.abs(z_reward) > threshold
        j, z, total = pairs.row, pairs.col, pairs.data
        square = np.asarray(self.pairs_sq[j, z]).ravel()
        cross = np.asarray(self.pairs_c[j, z]).ravel()
        rate = self.next_total / max(self.live_steps, 1.0)
        numerator = total - self.c_total[j] * rate[z]
        variance = square - 2.0 * rate[z] * cross + rate[z] ** 2 * self.c_square[j]
        z_pair = np.divide(numerator, np.sqrt(np.maximum(variance, 0.0)), out=np.zeros_like(numerator),
                           where=variance > 0.0)
        strong = z_pair > threshold
        graph = sparse.csr_matrix((np.ones(int(strong.sum())), (j[strong], z[strong])), shape=(self.dim, self.dim))
        graph = graph + graph.T
        linked = np.asarray((graph != 0).sum(axis=1)).ravel() > 0
        if not linked.any():
            return np.empty(0, dtype=np.int64)
        _, label = connected_components(graph, directed=False)
        relevant = np.unique(label[rewarded & linked])
        if not relevant.size:
            sizes = np.bincount(label[linked])
            relevant = np.array([int(np.argmax(sizes))])
        return np.flatnonzero(linked & ~np.isin(label, relevant)).astype(np.int64)
