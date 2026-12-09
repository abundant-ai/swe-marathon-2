"""Online clustering of observation rows that never repeat exactly.

When a state's features reach the learner through a noisy sensor, the same state never shows the
same row twice, so rows cannot serve as model states. ``Denoiser`` groups rows whose exact parts
agree (feature indices and, in evaluation, the policy rows). Within a group it assigns each row to
the nearest cluster mean when the row lies inside that cluster's radius, and opens a new cluster
otherwise; later rows of the same call are tested against the new clusters' running means, and new
clusters whose means are closer than the noise allows are merged before their ids are handed out.
A cluster's first row (its leader) gives it a stable key; its running mean is the denoised feature
row that the readout regresses on.

The noise model behind the radius: an observation is x = m + e, with m the state's mean row and e
zero-mean noise with E‖e‖² = s² whose squared norm behaves like s²·χ²_ν/ν. Then the squared distance
from x to the mean of n other observations of the same state is about s²(1 + 1/n)·χ²_ν/ν, and the
radius of a cluster with n rows is

    r_n² = s² (1 + 1/n) (1 + Z √(2/ν)),

Z standard deviations above the mean of that law. s² and ν are estimated once, from the first
batch with enough rows: cluster a sample, take each multi-row cluster's residuals
‖x − mean‖² n/(n − 1), whose mean estimates s² and whose relative variance estimates 2/ν, and
re-cluster with the new radius; ``ROUNDS`` rounds in all. If most rows repeat exactly, the data are
noise-free and the denoiser stays off: every distinct row is its own key, as before.
"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np

# The calibration batch must hold at least this many live rows.
CALIBRATION_ROWS = 256
# At most this many rows enter the calibration.
CALIBRATION_SAMPLE = 4096
# Noise is assumed absent when at least this fraction of the calibration rows repeats exactly.
REPEAT_FRACTION = 0.5
# Standard deviations of the same-state distance law inside a cluster's radius. Every row is tested, so
# a small Z splits states: at Z = 3 about one row in 300 falls outside and opens a cluster of its own.
Z = 4.5
# Calibration rounds: initial radius from nearest-neighbour distances, then re-estimates.
ROUNDS = 3
# Rows compared at once against a group's cluster means.
CHUNK = 2048


class Clusters:
    """Leader clusters of the rows of one or more groups, with per-cluster radii."""

    def __init__(self, width: int) -> None:
        self.width = width
        self.group_ids: dict[bytes, int] = {}
        self.group_clusters: list[list[int]] = []  # cluster ids of each group
        self.sums: list[np.ndarray] = []
        self.counts: list[int] = []
        self.leaders: list[np.ndarray] = []

    def means(self, group: int) -> tuple[np.ndarray, np.ndarray]:
        """Means and counts of a group's clusters, in cluster order."""
        ids = self.group_clusters[group]
        if not ids:
            return np.empty((0, self.width)), np.empty(0)
        counts = np.array([self.counts[c] for c in ids], dtype=np.float64)
        return np.stack([self.sums[c] for c in ids]) / counts[:, None], counts

    def assign(self, exact: Sequence[bytes], rows: np.ndarray, radius2) -> np.ndarray:
        """Cluster ids of ``rows``; ``radius2(counts)`` gives the squared radius of each cluster."""
        out = np.empty(len(rows), dtype=np.int64)
        by_group: dict[int, list[int]] = {}
        for i, e in enumerate(exact):
            g = self.group_ids.get(e)
            if g is None:
                g = self.group_ids[e] = len(self.group_clusters)
                self.group_clusters.append([])
            by_group.setdefault(g, []).append(i)
        for g, members in by_group.items():
            members = np.asarray(members)
            x = rows[members]
            local = np.full(len(members), -1, dtype=np.int64)
            means, counts = self.means(g)
            if means.shape[0]:
                msq = (means * means).sum(axis=1)
                limit = radius2(counts)
                for start in range(0, len(members), CHUNK):
                    part = x[start:start + CHUNK]
                    dist = (part * part).sum(axis=1)[:, None] + msq[None, :] - 2.0 * (part @ means.T)
                    best = dist.argmin(axis=1)
                    ok = dist[np.arange(len(part)), best] <= limit[best]
                    local[start:start + CHUNK] = np.where(ok, best, -1)
            # rows outside every existing cluster open clusters one at a time, in order; a later such
            # row joins the nearest new cluster whose running mean lies within that cluster's radius
            fresh: list[int] = []  # local indices of the clusters opened here
            fresh_sums: list[np.ndarray] = []
            fresh_counts: list[int] = []
            for j in np.flatnonzero(local < 0).tolist():
                if fresh:
                    n = np.asarray(fresh_counts, dtype=np.float64)
                    d = ((np.stack(fresh_sums) / n[:, None] - x[j]) ** 2).sum(axis=1)
                    inside = d <= radius2(n)
                    if inside.any():
                        f = int(np.where(inside, d, np.inf).argmin())
                        local[j] = fresh[f]
                        fresh_sums[f] = fresh_sums[f] + x[j]
                        fresh_counts[f] += 1
                        continue
                self.counts.append(0)
                self.sums.append(np.zeros(self.width))
                self.leaders.append(x[j].copy())
                local[j] = len(self.group_clusters[g])
                fresh.append(int(local[j]))
                fresh_sums.append(x[j].copy())
                fresh_counts.append(1)
                self.group_clusters[g].append(len(self.counts) - 1)
            if len(fresh) > 1:
                local = self._merge_fresh(local, fresh, fresh_sums, fresh_counts, radius2)
            ids = np.asarray(self.group_clusters[g], dtype=np.int64)[local]
            if len(fresh) > 1:  # drop the clusters merged away
                used = set(local.tolist())
                dead = {self.group_clusters[g][f] for f in fresh if f not in used}
                self.group_clusters[g] = [c for c in self.group_clusters[g] if c not in dead]
            for c, row in zip(ids.tolist(), x):
                self.sums[c] += row
                self.counts[c] += 1
            out[members] = ids
        return out


    @staticmethod
    def _merge_fresh(local, fresh, sums, counts, radius2):
        """Merge clusters opened in one call whose means are closer than their noise allows.

        Two clusters of n₁ and n₂ rows of one state have means about s²(1/n₁ + 1/n₂)·χ²_ν/ν apart.
        ``radius2(n) - radius2(∞)`` is s²/n times the same factor, so the merge test is
        d² ≤ (radius2(n₁) − radius2(∞)) + (radius2(n₂) − radius2(∞)). The ids are not handed out yet,
        so a merged cluster simply disappears from its group; its slots stay empty.
        """
        base = float(radius2(np.array([np.inf]))[0])
        sums = np.stack(sums)
        counts = np.asarray(counts, dtype=np.float64)
        target = {f: f for f in fresh}

        def ratios(i: int) -> np.ndarray:
            """Squared distance from cluster i's mean to every mean, over the merge threshold."""
            m = sums / counts[:, None]
            d = ((m - m[i]) ** 2).sum(axis=1)
            extra = radius2(counts) - base
            out = d / (extra + extra[i])
            out[i] = np.inf
            return out

        m = sums / counts[:, None]
        sq = (m * m).sum(axis=1)
        extra = radius2(counts) - base
        ratio = (sq[:, None] + sq[None, :] - 2.0 * (m @ m.T)) / (extra[:, None] + extra[None, :])
        np.fill_diagonal(ratio, np.inf)
        while True:  # merge the closest pair until none is within the threshold
            i, j = np.unravel_index(int(ratio.argmin()), ratio.shape)
            if not ratio[i, j] <= 1.0:
                break
            a, b = (i, j) if i < j else (j, i)
            sums[a] += sums[b]
            counts[a] += counts[b]
            sums[b] = 0.0
            counts[b] = np.inf  # a dead cluster: its threshold is infinite, its ratios are set to inf
            target[fresh[b]] = fresh[a]
            ratio[b, :] = ratio[:, b] = np.inf
            row = ratios(a)
            row[~np.isfinite(counts)] = np.inf
            ratio[a, :] = ratio[:, a] = row
        for f in fresh:  # follow merge chains
            t = target[f]
            while target[t] != t:
                t = target[t]
            target[f] = t
        return np.array([target.get(int(v), int(v)) for v in local], dtype=np.int64)


def noise_law(clusters: Clusters, rows: np.ndarray, ids: np.ndarray) -> tuple[float, float] | None:
    """Estimates of s² and ν from the residuals of clusters with at least two rows."""
    counts = np.asarray(clusters.counts, dtype=np.float64)
    sums = np.stack(clusters.sums)
    n = counts[ids]
    keep = n >= 2
    if keep.sum() < 8:
        return None
    resid = ((rows[keep] - sums[ids[keep]] / n[keep, None]) ** 2).sum(axis=1) * n[keep] / (n[keep] - 1)
    s2 = float(resid.mean())
    if s2 <= 0.0:
        return None
    rel = float(resid.var()) / (s2 * s2)
    nu = float(np.clip(2.0 / rel if rel > 0 else rows.shape[1], 1.0, rows.shape[1]))
    return s2, nu


class Denoiser:
    """Maps observation rows to stable cluster keys and keeps each cluster's mean row."""

    def __init__(self) -> None:
        self.decided = False
        self.enabled = False
        self.s2 = 0.0
        self.nu = 1.0
        self.pending: list[tuple[bytes, np.ndarray]] = []  # rows seen before the calibration
        self.clusters: Clusters | None = None

    def radius2(self, counts: np.ndarray) -> np.ndarray:
        """Squared radius of clusters with the given numbers of rows."""
        return self.s2 * (1.0 + 1.0 / np.maximum(counts, 1.0)) * (1.0 + Z * np.sqrt(2.0 / self.nu))

    def calibrate(self, exact: Sequence[bytes], rows: Sequence[np.ndarray]) -> bool:
        """Decide from the rows seen so far whether to denoise; False while there are too few rows."""
        if self.decided:
            return True
        if len(rows) < CALIBRATION_ROWS:
            return False
        self.decided = True
        keys = [e + r.tobytes() for e, r in zip(exact, rows)]
        _, counts = np.unique(np.array(keys, dtype=object), return_counts=True)
        if float(counts[counts > 1].sum()) / len(keys) >= REPEAT_FRACTION:
            return True
        exact, x = list(exact[:CALIBRATION_SAMPLE]), np.stack(rows[:CALIBRATION_SAMPLE])
        # initial radius: the median distance from a row to its nearest other row in its group
        nearest = []
        for e in set(exact):
            members = [i for i, f in enumerate(exact) if f == e]
            if len(members) >= 2:
                y = x[members]
                sq = (y * y).sum(axis=1)
                dist = sq[:, None] + sq[None, :] - 2.0 * (y @ y.T)
                np.fill_diagonal(dist, np.inf)
                nearest.append(np.maximum(dist.min(axis=1), 0.0))
        if not nearest:
            return True
        d2 = float(np.median(np.concatenate(nearest)))
        if d2 <= 0.0:
            return True
        self.s2, self.nu = d2 / 2.0, float(x.shape[1])
        for _ in range(ROUNDS):
            trial = Clusters(x.shape[1])
            ids = trial.assign(exact, x, self.radius2)
            law = noise_law(trial, x, ids)
            if law is None:
                break
            self.s2, self.nu = law
        self.enabled = True
        self.clusters = Clusters(x.shape[1])
        return True

    def assign(self, exact: Sequence[bytes], rows: np.ndarray) -> np.ndarray:
        """Cluster ids of ``rows`` (shape ``(n, D)``), opening clusters and updating their means."""
        assert self.clusters is not None
        return self.clusters.assign(exact, rows, self.radius2)

    @property
    def leaders(self) -> list[np.ndarray]:
        return self.clusters.leaders if self.clusters is not None else []

    def mean(self, cluster: int) -> np.ndarray:
        """The current mean row of a cluster."""
        assert self.clusters is not None
        return self.clusters.sums[cluster] / self.clusters.counts[cluster]
