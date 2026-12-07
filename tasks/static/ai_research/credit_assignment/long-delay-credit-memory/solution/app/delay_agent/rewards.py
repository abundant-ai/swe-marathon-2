"""Pooled reward estimates: the first half of the credit-assignment rule.

The expected reward of a transition is estimated for each finest cell
``(memory, symbol, steps since event, action, ends episode)``. Most such cells
see few samples and pure distractor noise, so the estimate is an additive
model whose terms are refined only where the data demand it. Every term is
computed on the rewards with the earlier terms removed:

1. ``mu(symbol, ends)``, the mean reward of the symbol, itself pooled to the
   mean over all symbols unless it differs. Without this level, two arms that
   look different but carry the same zero-mean noise would get two separately
   estimated noise means, and summed over 2,000 steps their difference is as
   large as the payoff;
2. an action effect per ``(symbol, action, ends)``;
3. an elapsed-steps effect per ``(symbol, steps, ends)``, so that an episode
   that ends at the step where a payoff is due is told apart from one that
   times out a step early;
4. a memory effect refined along the memory trie,
   ``(first event, symbol, ends) -> (first two events, symbol, ends) -> ...
   -> (memory, symbol, ends)``. Each event is kept only where it changes the
   reward, so a reward that depends on the cue and the turn but not on the
   actions in between pools over everything else (a variable-order context model);
5. interactions, each predicted from the terms above: memory x steps
   ``(memory, symbol, steps, ends)``, memory x action ``(memory, symbol,
   action, ends)``, and finally the cell itself.

At every refinement a group keeps its own mean only if it has at least
``min_count`` samples and its mean differs from the prediction by more than
``z`` standard errors (with its variance shrunk toward the parent's and
never below it, unless all its rewards are identical); otherwise it takes the
prediction. A zero-mean distractor reward therefore gets the same pooled
value in every history, which cancels when two decisions are compared,
instead of adding the noise of thousands of steps to each return; and actions
that do not matter share one estimate, so a maximum over them adds no bias.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class CellStats:
    """Sufficient statistics of the finest reward cells.

    Attributes:
        state: State id of each cell (encodes memory, symbol and steps).
        node, symbol, action, ends, tau: Cell coordinates, one entry per cell.
        ancestors: ``(levels, cells)`` memory node of each cell truncated to
            its first ``j`` events, for ``j = 0 .. levels - 1``.
        count, total, squares: Sample count, reward sum, and squared-reward sum.
    """

    state: np.ndarray
    node: np.ndarray
    symbol: np.ndarray
    action: np.ndarray
    ends: np.ndarray
    tau: np.ndarray
    ancestors: np.ndarray
    count: np.ndarray
    total: np.ndarray
    squares: np.ndarray


def _groups(code: np.ndarray) -> tuple[np.ndarray, int]:
    _, inverse = np.unique(code, return_inverse=True)
    inverse = inverse.reshape(-1)
    return inverse, int(inverse.max()) + 1 if len(inverse) else 0


def _moments(index: np.ndarray, size: int, n: np.ndarray, total: np.ndarray,
             squares: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    count = np.bincount(index, weights=n, minlength=size)
    mean = np.bincount(index, weights=total, minlength=size) / np.maximum(count, 1)
    second = np.bincount(index, weights=squares, minlength=size) / np.maximum(count, 1)
    var = np.maximum(second - mean * mean, 0.0) * count / np.maximum(count - 1, 1)
    return count, mean, var


def _refine(index: np.ndarray, size: int, n: np.ndarray, total: np.ndarray, squares: np.ndarray,
            prior: np.ndarray | None, prior_var: np.ndarray | None, z: float, min_count: int,
            prior_weight: float) -> tuple[np.ndarray, np.ndarray]:
    """Estimate and variance per cell row for the groups ``index``, gated against a per-row prior."""
    count, mean, var = _moments(index, size, n, total, squares)
    if prior is None:
        return mean[index], var[index]
    p = np.zeros(size)
    pv = np.zeros(size)
    p[index], pv[index] = prior, prior_var
    # A noisy group's variance is never taken below its parent's: with a handful
    # of samples a small sample variance is luck, and across 10^5 cells luck
    # happens. A group whose rewards are all identical is deterministic (noise
    # is continuous, so exact ties do not happen by chance) and has no noise.
    deterministic = (count >= min_count) & (var <= 1e-12 * (1.0 + mean * mean))
    noise = np.where(deterministic, 0.0, np.maximum((count * var + prior_weight * pv) / (count + prior_weight), pv))
    score = np.abs(mean - p) / np.sqrt(noise / np.maximum(count, 1) + 1e-18)
    keep = (count >= min_count) & (score > z)
    return np.where(keep, mean, p)[index], noise[index]


def _shift(n: np.ndarray, total: np.ndarray, squares: np.ndarray,
           offset: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Sums and square sums of the rewards minus a per-cell offset."""
    return total - n * offset, squares - 2.0 * offset * total + n * offset * offset


def pooled_means(cells: CellStats, z: tuple[float, ...], min_count: int, prior_weight: float) -> np.ndarray:
    """Estimated expected reward of every finest cell, as described in the module docstring.

    Args:
        cells: Cell statistics.
        z: Thresholds for the symbol mean, the action effect, the steps effect, each memory
            level, the memory x steps interaction, the memory x action
            interaction, and the finest cell.
        min_count: Fewest samples a group needs to keep its own mean.
        prior_weight: Pseudo-samples of the parent's variance in a group's variance.
    """
    n, total, squares = cells.count, cells.total, cells.squares
    sym = cells.symbol.astype(np.int64)
    act = cells.action.astype(np.int64)
    end = cells.ends.astype(np.int64)
    node = cells.node.astype(np.int64)
    steps = cells.state.astype(np.int64)  # the state id fixes (memory, symbol, steps)
    args = (min_count, prior_weight)
    z_symbol, z_action, z_steps, z_memory, z_memory_steps, z_memory_action, z_cell = z

    g_s = _groups(sym * 2 + end)
    root, root_var = _refine(end, 2, n, total, squares, None, None, 0.0, *args)
    mu, mu_var = _refine(*g_s, n, total, squares, root, root_var, z_symbol, *args)

    est, _ = _refine(*_groups((sym * 16 + act) * 2 + end), n, total, squares, mu, mu_var, z_action, *args)
    action_effect = est - mu
    t1, q1 = _shift(n, total, squares, action_effect)

    tau = cells.tau.astype(np.int64)
    est, _ = _refine(*_groups((sym << 17 | tau) * 2 + end), n, t1, q1, mu, mu_var, z_steps, *args)
    steps_effect = est - mu
    t2, q2 = _shift(n, t1, q1, steps_effect)

    base, var = _refine(end, 2, n, t2, q2, None, None, 0.0, *args)
    base, var = _refine(*g_s, n, t2, q2, base, var, z_symbol, *args)
    for level in range(1, len(cells.ancestors)):
        group = _groups(((cells.ancestors[level].astype(np.int64) << 18) + sym) * 2 + end)
        base, var = _refine(*group, n, t2, q2, base, var, z_memory, *args)
    memory_effect = base

    # Interactions: memory x steps on rewards without the action effect, then memory x action, then the cell.
    with_steps, var_steps = _refine(*_groups(steps * 2 + end), n, t1, q1, memory_effect + steps_effect, var,
                                    z_memory_steps, *args)
    with_action, var_action = _refine(*_groups((((node << 18) + sym) * 16 + act) * 2 + end), n, total, squares,
                                      memory_effect + steps_effect + action_effect, var, z_memory_action, *args)
    prediction = with_action + (with_steps - memory_effect - steps_effect)
    cell, _ = _refine(np.arange(len(n)), len(n), n, total, squares, prediction, np.maximum(var_steps, var_action),
                      z_cell, *args)
    return cell
