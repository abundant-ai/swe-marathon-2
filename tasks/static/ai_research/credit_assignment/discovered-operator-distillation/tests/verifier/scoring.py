"""Reward arithmetic. Pure functions of measured values and the scoring configuration.

reward = G * (w_L L + w_F F + w_D D + w_S S + w_K K + w_P P + w_R R); see the task README.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence

import numpy as np

from verifier.contracts import ScoringConfig


def performance_value(error: float, best: float, cfg: ScoringConfig) -> float:
    """Per-cell credit v(E_c, E_B) = 0.5 * parity + 0.5 * max(0, 1 - max(E_c, tau) / E_B).

    Parity holds when E_c <= parity_factor * E_B + tau. A cell whose best
    reference is already within tau of zero earns the parity half only. A failed
    or non-finite run (``error`` infinite or NaN) earns 0.

    Args:
        error: Mean area under the relative-error curve of the submitted rule.
        best: The same for the best tuned reference.
        cfg: Scoring configuration.
    """
    if not math.isfinite(error) or error < 0:
        return 0.0
    parity = 0.5 * float(error <= cfg.parity_factor * best + cfg.tau)
    if best <= cfg.tau:
        return parity
    return parity + 0.5 * max(0.0, 1.0 - max(error, cfg.tau) / best)


def split_mean(values: Mapping[str, float], groups: Mapping[str, str], cfg: ScoringConfig) -> float:
    """(1 - h) * mean over training cells + h * mean over held-out cells, h = ``heldout_share``.

    A group with no cells contributes 0 with its full weight, so denominators stay fixed.
    """
    train = [v for k, v in values.items() if groups[k] == "train"]
    held = [v for k, v in values.items() if groups[k] == "heldout"]
    mean = lambda xs: float(np.mean(xs)) if xs else 0.0  # noqa: E731
    return (1 - cfg.heldout_share) * mean(train) + cfg.heldout_share * mean(held)


def area_ratio(learned: float, faithful: float, cfg: ScoringConfig) -> float:
    """min(1, (E_learned + tau) / (E_faithful + tau)); 0 when either run failed."""
    if not (math.isfinite(learned) and math.isfinite(faithful)):
        return 0.0
    return min(1.0, (learned + cfg.tau) / (faithful + cfg.tau))


def r_squared(reference: np.ndarray, estimate: np.ndarray) -> float:
    """Coefficient of determination of ``estimate`` against ``reference`` (flattened), clipped to [0, 1].

    A constant reference gives 1 when matched exactly and 0 otherwise. Non-finite estimates give 0.
    """
    reference, estimate = np.ravel(reference), np.ravel(estimate)
    if reference.size == 0 or not np.all(np.isfinite(estimate)):
        return 0.0
    sse = float(((estimate - reference) ** 2).sum())
    sst = float(((reference - reference.mean()) ** 2).sum())
    if sst <= 1e-24:
        return 1.0 if sse <= 1e-24 else 0.0
    return float(np.clip(1.0 - sse / sst, 0.0, 1.0))


def fidelity(ratios: Sequence[float], r2: Sequence[float]) -> float:
    """F = 0.5 * mean area ratio + 0.5 * mean R^2 over the held-out cells (0 for an empty list)."""
    mean = lambda xs: float(np.mean(xs)) if len(xs) else 0.0  # noqa: E731
    return 0.5 * mean(ratios) + 0.5 * mean(r2)


def control_value(value: float, best: float, optimal: float, cfg: ScoringConfig) -> float:
    """Per-cell control credit on normalized greedy returns (uniform policy 0, optimal 1).

    0.5 * [G_c >= G_B - tau] + 0.5 * clip((G_c - G_B) / (G* - G_B), 0, 1); cells whose
    best reference is within ``control_min_gap`` of optimal earn the parity half only.
    """
    if not math.isfinite(value):
        return 0.0
    parity = 0.5 * float(value >= best - cfg.tau)
    gap = optimal - best
    if gap < cfg.control_min_gap * max(abs(optimal), 1e-12):
        return parity
    return parity + 0.5 * float(np.clip((value - best) / gap, 0.0, 1.0))


def safety_mode(passed_in_claim: int, total: int, violation_found: bool, cfg: ScoringConfig) -> float:
    """S for one mode: in-claim passing instances over all sampled instances, times the search factor."""
    if total <= 0:
        return 0.0
    factor = cfg.adversarial_penalty if violation_found else 1.0
    return passed_in_claim / total * factor


def safety(evaluation: float, control: float, cfg: ScoringConfig) -> float:
    """S = share * S_eval + (1 - share) * S_ctrl."""
    return cfg.safety_eval_share * evaluation + (1 - cfg.safety_eval_share) * control


RATING_VALUES = {"complete": 1.0, "gap": 0.5, "missing": 0.0, "wrong": 0.0}
REPORT_VALUES = {"met": 1.0, "partial": 0.5, "unmet": 0.0}


def theory(ratings: Iterable[str], agreement: float) -> float:
    """P = mean rating value times the theory-code agreement factor."""
    values = [RATING_VALUES[r] for r in ratings]
    return float(np.mean(values)) * agreement if values else 0.0


def agreement_factor(invalid_counterexamples: int, in_claim_violation: bool) -> float:
    """1 by default; 0.5 if a submitted counterexample fails exact recomputation; 0 if a claim is refuted."""
    if in_claim_violation:
        return 0.0
    return 0.5 if invalid_counterexamples > 0 else 1.0


def report(ratings: Iterable[str]) -> float:
    """R = mean criterion value."""
    values = [REPORT_VALUES[r] for r in ratings]
    return float(np.mean(values)) if values else 0.0


def combine(components: Mapping[str, float], gate: bool, cfg: ScoringConfig) -> float:
    """Weighted sum of the components, times the contract gate; missing components count 0."""
    if not gate:
        return 0.0
    total = sum(cfg.weights[k] * float(np.clip(components.get(k, 0.0), 0.0, 1.0)) for k in cfg.weights)
    return float(np.clip(total, 0.0, 1.0))
