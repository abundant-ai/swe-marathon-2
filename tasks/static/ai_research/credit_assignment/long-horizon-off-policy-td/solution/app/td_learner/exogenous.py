"""Find features driven by an exogenous process: predictable, but irrelevant to reward and value.

A feature index j is *relevant* if its value is associated with the reward, or with the next
step's value of a relevant feature. Exogenous features follow a process that is independent of
the state, the actions and the rewards, so they have no such association, while they are
strongly associated with their own future values.

Statistics, accumulated incrementally, for every feature row of an action label a:

- reward association: sum_t x_j(t) (r_t - mean r), for each feature j;
- return association: sum_t x_j(t) (G_t - mean G), with G_t = r_t + d_t G_{t+1} the discounted
  return to the end of the episode (d_t the step's discount). A feature that matters for value is
  associated with the return even when it is far from any reward, as the first steps of a long
  delay are; one driven by an exogenous process is associated with neither;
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
compared (2 dim reward and return tests plus the pairs seen) and clusters the variance
clusters seen so far. The threshold grows like sqrt(log n), so
on a fixed problem a statistic whose population value is zero (size O(sqrt(log log n))) is
eventually below it, and one whose value is not zero (size of order sqrt(n)) eventually above it.

Episode rates: for every episode and index, the index's total value over the episode's steps
and action rows divided by the episode's length. Given the state process, an exogenous index's
rate has the same expectation in every episode, so it is uncorrelated with any function of the
states; parts of the state space that never meet in one episode, such as the branches of a
choice made at the start, have strongly dependent rates.

Decision (``decide``): the significant one-step associations form an undirected graph on feature
indices. Each connected component that contains a reward-associated feature is relevant; if no
feature is reward-associated yet, the largest component is. Two components are *rate-linked* if
their episode rates are associated (z across episodes, which are independent, for each pair of
linked components, with threshold max(6, sqrt(2 log(pairs * episodes)))). Every component
reachable from a relevant one through rate links is relevant too. Every other linked component
is dropped.
Indices with no significant association are kept: too little evidence to drop them.
"""

from __future__ import annotations

import numpy as np
from scipy import sparse
from scipy.sparse.csgraph import connected_components

BLOCK = 100  # steps per variance cluster
Z_FLOOR = 6.0  # smallest association threshold
MAX_SLOTS = 24  # the detector is off for denser rows (cost grows with the square of the slots)
RATE_TOLERANCE = 1e-9  # relative spread below which an episode rate counts as constant
CONSOLIDATE = 64  # merge buffered pair sums after this many batches


class Detector:
    """Incremental cluster-robust association statistics and the exogenous-feature decision."""

    def __init__(self, dim: int, actions: int, slots: int):
        self.dim, self.actions = dim, actions
        # off for one-slot rows: a chain needs an index of its own in every row, so one-hot
        # rows cannot carry one, and there the packets stay exactly the states
        self.enabled = 1 < slots <= MAX_SLOTS
        self.steps = 0
        self.clusters = 0
        self.episode_index: list[np.ndarray] = []  # per episode: indices with a nonzero rate
        self.episode_rate: list[np.ndarray] = []  # and their rates
        self.episode_size: list[np.ndarray] = []  # and the rates of their absolute values
        self.live_steps = 0.0
        self.reward_total = 0.0
        # reward association, per feature: sums over clusters of a = sum x r, b = sum x, and products
        self.ra = np.zeros(dim)
        self.return_total = 0.0
        self.ga = np.zeros(dim)
        self.gaa = np.zeros(dim)
        self.gab = np.zeros(dim)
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
            returns = np.empty(T)
            ahead = 0.0
            for t in range(T - 1, -1, -1):
                ahead = rewards[t] + episode.discounts[t] * ahead
                returns[t] = ahead
            self.return_total += float(returns.sum())
            seen_index, seen_value = [], []
            for action in range(self.actions):
                now = self._rows(episode.feature_index[:T], episode.feature_value[:T], action)
                seen_index.append(now.indices)
                seen_value.append(now.data)
                nxt = sparse.diags(live) @ self._rows(episode.feature_index[1:], episode.feature_value[1:], action)
                a = (member @ sparse.diags(rewards) @ now).toarray()
                b = (member @ now).toarray()
                c = (member @ sparse.diags(live) @ now).toarray()  # cluster sums over live steps
                self.ra += a.sum(axis=0)
                self.rb += b.sum(axis=0)
                self.raa += (a * a).sum(axis=0)
                self.rab += (a * b).sum(axis=0)
                self.rbb += (b * b).sum(axis=0)
                g = (member @ sparse.diags(returns) @ now).toarray()
                self.ga += g.sum(axis=0)
                self.gaa += (g * g).sum(axis=0)
                self.gab += (g * b).sum(axis=0)
                self.c_total += c.sum(axis=0)
                self.c_square += (c * c).sum(axis=0)
                self.next_total += np.asarray(nxt.sum(axis=0)).ravel()
                for cluster in range(count):
                    lo, hi = cluster * BLOCK, min(T, (cluster + 1) * BLOCK)
                    moment = (now[lo:hi].T @ nxt[lo:hi]).tocoo()
                    if moment.nnz:
                        self.buffer.append((moment.row, moment.col, moment.data, c[cluster][moment.row]))
            seen = np.concatenate(seen_index).astype(np.int64)
            unique, where = np.unique(seen, return_inverse=True)
            self.episode_index.append(unique.astype(np.int32))
            values = np.concatenate(seen_value)
            self.episode_rate.append(np.bincount(where, weights=values) / T)
            self.episode_size.append(np.bincount(where, weights=np.abs(values)) / T)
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
        tests = 2 * self.dim + pairs.nnz
        threshold = max(Z_FLOOR, float(np.sqrt(2.0 * np.log(max(2.0, tests * max(1, self.clusters))))))
        mean_return = self.return_total / self.steps
        numerator = self.ga - mean_return * self.rb
        variance = self.gaa - 2.0 * mean_return * self.gab + mean_return**2 * self.rbb
        z_return = np.divide(numerator, np.sqrt(np.maximum(variance, 0.0)), out=np.zeros(self.dim),
                             where=variance > 0.0)
        rewarded = (np.abs(z_reward) > threshold) | (np.abs(z_return) > threshold)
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
        relevant = self._episode_links(label, linked, relevant)
        return np.flatnonzero(linked & ~np.isin(label, relevant)).astype(np.int64)

    def _episode_links(self, label: np.ndarray, linked: np.ndarray, relevant: np.ndarray) -> np.ndarray:
        """Add to ``relevant`` every component joined to it by a chain of episode-rate links.

        Two components are linked if their per-episode rates are associated (a z across
        episodes, which are independent, for each pair of components); the kept set is every
        component reachable from ``relevant`` in that graph.
        """
        n = len(self.episode_index)
        components = np.unique(label[linked])
        if n < 2 or components.size < 2:
            return relevant
        rows = np.repeat(np.arange(n), [len(i) for i in self.episode_index])
        rates = sparse.csr_matrix((np.concatenate(self.episode_rate), (rows, np.concatenate(self.episode_index))),
                                  shape=(n, self.dim))
        member = np.flatnonzero(linked)
        position = np.searchsorted(components, label[member])
        select = sparse.csr_matrix((np.ones(member.size), (member, position)), shape=(self.dim, components.size))
        own = np.asarray((rates @ select).todense())  # (episodes, components)
        sizes = sparse.csr_matrix((np.concatenate(self.episode_size), (rows, np.concatenate(self.episode_index))),
                                  shape=(n, self.dim))
        scale = np.asarray((sizes @ select).todense()).max(axis=0)
        own -= own.mean(axis=0)
        # a rate that is constant in exact arithmetic (a component on at every step, say) leaves only
        # rounding noise here, whose z is meaningless; such a component has no rate link. The noise is
        # relative to the rate of the absolute values summed (signed values can cancel to a rate of
        # 0), so the test uses the largest such size; it does not change when every feature value is
        # multiplied by the same positive number.
        own[:, np.abs(own).max(axis=0) <= RATE_TOLERANCE * scale] = 0.0
        total = own.T @ own
        variance = (own**2).T @ (own**2)
        z = np.divide(total, np.sqrt(variance), out=np.zeros_like(total), where=variance > 0.0)
        k = components.size
        threshold = max(Z_FLOOR, float(np.sqrt(2.0 * np.log(max(2.0, k * (k - 1) / 2.0 * n)))))
        edges = np.abs(z) > threshold
        np.fill_diagonal(edges, False)
        _, group = connected_components(sparse.csr_matrix(edges), directed=False)
        start = np.searchsorted(components, relevant)
        reached = np.isin(group, group[start])
        return np.union1d(relevant, components[reached]).astype(np.int64)
