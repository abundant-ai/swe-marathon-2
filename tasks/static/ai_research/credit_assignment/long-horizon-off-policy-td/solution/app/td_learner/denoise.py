"""Online clustering of observation rows that never repeat exactly.

When a state's features reach the learner through a noisy sensor, the same state never shows the
same row twice, so rows cannot serve as model states. ``Denoiser`` groups rows whose exact parts
agree (feature indices and, in evaluation, the policy rows). Within a group it assigns each row to
the nearest cluster mean when the row lies inside that cluster's radius, and opens a new cluster
otherwise. A cluster's first row (its leader) gives it a stable key; its running mean is the
denoised feature row that the readout regresses on.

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
# Standard deviations of the same-state distance law inside a cluster's radius.
Z = 3.0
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
            # row joins a new cluster if it lies within the radius of a one-row cluster of its leader
            fresh: list[int] = []
            alone = float(radius2(np.ones(1))[0])
            for j in np.flatnonzero(local < 0).tolist():
                if fresh:
                    lead = np.stack([self.leaders[self.group_clusters[g][f]] for f in fresh])
                    d = ((lead - x[j]) ** 2).sum(axis=1)
                    f = int(d.argmin())
                    if d[f] <= alone:
                        local[j] = fresh[f]
                        continue
                self.counts.append(0)
                self.sums.append(np.zeros(self.width))
                self.leaders.append(x[j].copy())
                local[j] = len(self.group_clusters[g])
                fresh.append(int(local[j]))
                self.group_clusters[g].append(len(self.counts) - 1)
            ids = np.asarray(self.group_clusters[g], dtype=np.int64)[local]
            for c, row in zip(ids.tolist(), x):
                self.sums[c] += row
                self.counts[c] += 1
            out[members] = ids
        return out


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
