"""Grouping observation rows that never repeat exactly into cells, one per latent state.

When a state's features reach the learner through a noisy sensor, the same state never shows the
same row twice, so rows cannot serve as model states. ``Denoiser`` groups rows whose exact parts
agree (feature indices and, in evaluation, the policy rows) and, within a group, maps each row to a
*cell*. If some center lies within its cell's radius, the row joins the nearest center's cell;
otherwise it opens a new cell centered on the row. Assignment is causal: a row's cell depends only on
the row and on rows assigned before it, and a row never changes cell afterwards. Nothing is merged.
Within one call the rows of a chunk are compared with the centers as they stood before the chunk,
and with the current centers of cells opened earlier in the chunk.

The noise model behind the radius: an observation is x = m + e, with m the state's mean row and e
zero-mean noise with E‖e‖² = s² whose squared norm behaves like s²·χ²_ν/ν. A new observation of a
state is about s²(1 + 1/c)·χ²_ν/ν from the mean of c earlier ones, so a cell whose center averages
c rows (c ≤ FREEZE) has, once its group has seen N rows, the squared radius

    r² = s² (1 + 1/c) q_N,    q_N = max(1 + Z √(2/ν), q*),   (ν/2)(q* − 1 − log q*) = TAIL · log N.

The first branch is Z standard deviations of χ²_ν/ν above its mean; the second is the level that
χ²_ν/ν exceeds with probability at most N^−TAIL (Chernoff), so the chance that a row is
outside its own state's cell is summable and, by Borel–Cantelli, only finitely many cells open. A
cell's center is the mean of its first ``FREEZE`` rows and is then frozen; once no cell opens and
every center has stopped moving, the map from rows to cells is the fixed nearest-center map.
Each cell also keeps the mean of all its rows, the denoised feature row the readout regresses on.

s² and ν are estimated once, from at most ``CALIBRATION_SAMPLE`` rows: cluster them with the rule
above at the fixed level 1 + Z √(2/ν), take the residuals ‖x − mean‖² n/(n − 1) of cells with two or more rows, whose mean
estimates s² and whose relative variance estimates 2/ν, and repeat ``ROUNDS`` times. The decision
to denoise is made on a window of at least ``CALIBRATION_ROWS`` rows: if any row of the window
repeats exactly, the data are taken to be noise-free and the denoiser stays off for good (under a
continuous noise law a repeat has probability zero). If no group of the window has two rows to
compare, the decision waits for the next window.
"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np

# A decision window must hold at least this many live rows.
CALIBRATION_ROWS = 256
# At most this many rows enter a window; a full window without a pair to compare is dropped.
CALIBRATION_SAMPLE = 4096
# The smallest number of standard deviations of the same-state distance law in the opening radius.
Z = 4.5
# Calibration rounds: initial scale from nearest-neighbour distances, then re-estimates.
ROUNDS = 3
# The opening radius's tail probability decays like N^-TAIL in a group of N rows: summable, with room
# for the noise law to be estimated a third too narrow per degree of freedom.
TAIL = 1.5
# A cell's center is frozen once the cell has this many rows.
FREEZE = 64
# Rows compared at once against a group's centers.
CHUNK = 2048


def chernoff_level(x, nu: float) -> np.ndarray:
    """The q ≥ 1 with (ν/2)(q − 1 − log q) = x: by Chernoff, P(χ²_ν ≥ νq) ≤ e^{−x}."""
    t = 2.0 * np.asarray(x, dtype=np.float64) / nu
    lo, hi = np.ones_like(t), 3.0 + 2.0 * t + 2.0 * np.sqrt(t)
    for _ in range(60):  # q − 1 − log q is increasing on q ≥ 1
        mid = 0.5 * (lo + hi)
        above = mid - 1.0 - np.log(mid) >= t
        hi, lo = np.where(above, mid, hi), np.where(above, lo, mid)
    return hi


def opening_level(rows_seen, nu: float) -> np.ndarray:
    """q_N = max(1 + Z √(2/ν), the χ²_ν/ν level with Chernoff tail N^{−TAIL}) for a group of N rows."""
    log_n = np.log(np.maximum(rows_seen, 1.0))
    return np.maximum(1.0 + Z * np.sqrt(2.0 / nu), chernoff_level(TAIL * log_n, nu))


class Cells:
    """Cells of the rows of one or more groups: centers frozen after FREEZE rows, and full means."""

    def __init__(self, width: int) -> None:
        self.width = width
        self.group_ids: dict[bytes, int] = {}
        self.group_cells: list[list[int]] = []  # cell ids of each group
        self.group_rows: list[int] = []  # rows assigned in each group so far
        self.sums: list[np.ndarray] = []
        self.counts: list[int] = []
        self.centers: list[np.ndarray] = []
        self.leaders: list[np.ndarray] = []

    def _add(self, cell: int, row: np.ndarray) -> None:
        self.sums[cell] += row
        self.counts[cell] += 1
        if self.counts[cell] <= FREEZE:  # the center follows the mean until it is frozen
            self.centers[cell] = self.sums[cell] / self.counts[cell]

    def _open(self, group: int, row: np.ndarray) -> int:
        cell = len(self.counts)
        self.counts.append(0)
        self.sums.append(np.zeros(self.width))
        self.centers.append(row.copy())
        self.leaders.append(row.copy())
        self.group_cells[group].append(cell)
        return cell

    def assign(self, exact: Sequence[bytes], rows: np.ndarray, radius2) -> np.ndarray:
        """Cell ids of ``rows``, in order; ``radius2(c, N)`` is a cell's squared radius."""
        out = np.empty(len(rows), dtype=np.int64)
        by_group: dict[int, list[int]] = {}
        for i, e in enumerate(exact):
            g = self.group_ids.get(e)
            if g is None:
                g = self.group_ids[e] = len(self.group_cells)
                self.group_cells.append([])
                self.group_rows.append(0)
            by_group.setdefault(g, []).append(i)
        for g, members in by_group.items():
            x = rows[np.asarray(members)]
            for start in range(0, len(members), CHUNK):
                part = x[start:start + CHUNK]
                known = list(self.group_cells[g])
                seen = self.group_rows[g] + 1.0 + np.arange(len(part))
                if known:
                    centers = np.stack([self.centers[c] for c in known])
                    dist = ((part * part).sum(axis=1)[:, None] + (centers * centers).sum(axis=1)[None, :]
                            - 2.0 * (part @ centers.T))
                    weight = np.minimum([self.counts[c] for c in known], FREEZE).astype(np.float64)
                    covered = (dist <= radius2(weight[None, :], seen[:, None])).any(axis=1)
                    best = dist.argmin(axis=1)
                    best_d = dist[np.arange(len(part)), best]
                fresh: list[int] = []  # cells opened in this chunk
                for j, row in enumerate(part):
                    cell, d, inside = -1, np.inf, False
                    if known:
                        cell, d, inside = known[best[j]], best_d[j], bool(covered[j])
                    if fresh:
                        f = ((np.stack([self.centers[k] for k in fresh]) - row) ** 2).sum(axis=1)
                        weight_f = np.minimum([self.counts[k] for k in fresh], FREEZE).astype(np.float64)
                        inside = inside or bool((f <= radius2(weight_f, seen[j])).any())
                        k = int(f.argmin())
                        if f[k] < d:
                            cell, d = fresh[k], f[k]
                    if not inside:  # no center within its radius: open a cell on this row
                        cell = self._open(g, row)
                        fresh.append(cell)
                    self._add(cell, row)
                    out[members[start + j]] = cell
                self.group_rows[g] += len(part)
        return out


def noise_law(cells: Cells, rows: np.ndarray, ids: np.ndarray) -> tuple[float, float] | None:
    """Estimates of s² and ν from the residuals of cells with at least two rows."""
    counts = np.asarray(cells.counts, dtype=np.float64)
    sums = np.stack(cells.sums)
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
    """Maps observation rows to stable cell keys and keeps each cell's mean row."""

    def __init__(self) -> None:
        self.decided = False
        self.enabled = False
        self.s2 = 0.0
        self.nu = 1.0
        self.pending: list[tuple[bytes, np.ndarray]] = []  # the current decision window
        self.clusters: Cells | None = None

    def radius2(self, center_rows, rows_seen):
        """Squared radius of a cell whose center averages ``center_rows`` rows, in a group that has
        seen ``rows_seen`` rows."""
        return self.s2 * (1.0 + 1.0 / np.maximum(center_rows, 1.0)) * opening_level(rows_seen, self.nu)

    def _fixed_radius2(self, center_rows, rows_seen):
        """The calibration radius: Z standard deviations, without the growth in the number of rows."""
        return self.s2 * (1.0 + 1.0 / np.maximum(center_rows, 1.0)) * (1.0 + Z * np.sqrt(2.0 / self.nu))

    def calibrate(self, exact: Sequence[bytes], rows: Sequence[np.ndarray]) -> bool:
        """Decide from a window of rows whether to denoise; False while undecided.

        The caller keeps adding rows to the window while this returns False, and drops the window
        once it holds ``CALIBRATION_SAMPLE`` rows without a decision.
        """
        if self.decided:
            return True
        if len(rows) < CALIBRATION_ROWS:
            return False
        exact, rows = list(exact[:CALIBRATION_SAMPLE]), list(rows[:CALIBRATION_SAMPLE])  # the window
        keys = [e + r.tobytes() for e, r in zip(exact, rows)]
        if len(set(keys)) < len(keys):  # an exact repeat: noise-free data
            self.decided = True
            return True
        exact, x = list(exact[:CALIBRATION_SAMPLE]), np.stack(rows[:CALIBRATION_SAMPLE])
        # initial scale: the median distance from a row to its nearest other row in its group
        members_of: dict[bytes, list[int]] = {}
        for i, e in enumerate(exact):
            members_of.setdefault(e, []).append(i)
        nearest = []
        for members in members_of.values():
            if len(members) >= 2:
                y = x[members]
                sq = (y * y).sum(axis=1)
                dist = sq[:, None] + sq[None, :] - 2.0 * (y @ y.T)
                np.fill_diagonal(dist, np.inf)
                nearest.append(np.maximum(dist.min(axis=1), 0.0))
        if not nearest:
            return False  # no pair to compare in this window
        # the rows are pairwise distinct, so a zero median is rounding: floor it
        d2 = max(float(np.median(np.concatenate(nearest))), np.finfo(float).tiny)
        self.s2, self.nu = d2 / 2.0, float(x.shape[1])
        for _ in range(ROUNDS):
            trial = Cells(x.shape[1])
            ids = trial.assign(exact, x, self._fixed_radius2)
            law = noise_law(trial, x, ids)
            if law is None:
                break
            self.s2, self.nu = law
        self.decided = self.enabled = True
        self.clusters = Cells(x.shape[1])
        return True

    def assign(self, exact: Sequence[bytes], rows: np.ndarray) -> np.ndarray:
        """Cell ids of ``rows`` (shape ``(n, D)``), opening cells and updating their means."""
        assert self.clusters is not None
        return self.clusters.assign(exact, rows, self.radius2)

    @property
    def leaders(self) -> list[np.ndarray]:
        return self.clusters.leaders if self.clusters is not None else []

    def mean(self, cell: int) -> np.ndarray:
        """The mean of all rows of a cell."""
        assert self.clusters is not None
        return self.clusters.sums[cell] / self.clusters.counts[cell]
