"""Reward from predicted and true cycle counts.

R = 0.7 N + 0.2 T + 0.1 K, every term in [0, 1], with fixed denominators:
- N, decisions between two schedules of one kernel one setting apart: per pair 1 when the
  predicted order matches the true order, 1/2 when the two predictions are equal, 0 otherwise;
  A is the mean over all pairs and N = clip(2A - 1, 0, 1).
- T, picking the fastest of a kernel's candidates: q(s) = best true cycles / true cycles of s;
  the pick is one of the candidates with the lowest prediction, at random, so a kernel earns the
  mean q of those candidates; T = clip(sum(q(pick) - mean q) / sum(1 - mean q), 0, 1) over all
  kernels.
- K, ordering whole candidate lists: per kernel, (concordant - discordant) / P over the P candidate
  pairs whose true counts differ, a pair with equal predictions counting as neither;
  K = clip(mean over kernels, 0, 1).

Predictions are compared as IEEE double values. A kernel for which any candidate's prediction is
missing, not a number, not finite, not positive, or given more than once is undecided: all its
predictions count as equal.
"""

from __future__ import annotations

import math

WEIGHTS = {"N": 0.7, "T": 0.2, "K": 0.1}


def valid(v) -> bool:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return False
    try:
        f = float(v)  # an integer too large for a double is not a valid prediction
    except (OverflowError, ValueError):
        return False
    return math.isfinite(f) and f > 0


def kernel_predictions(
    ids: list[str], pred: dict, repeated: frozenset | set = frozenset()
) -> tuple[list[float], bool]:
    """The kernel's predictions as doubles, and whether the kernel is decided at all."""
    vals = [pred.get(i) for i in ids]
    if any(i in repeated for i in ids) or not all(valid(v) for v in vals):
        return [1.0] * len(ids), False
    return [float(v) for v in vals], True


def sign(x: float) -> int:
    return (x > 0) - (x < 0)


def order_agreement(pred: list[float], true: list[float]) -> float:
    """(concordant - discordant) / P over the P pairs whose true values differ; a pair with equal
    predictions counts as neither. 0 when no pair has different true values."""
    n = len(pred)
    concordant = discordant = pairs = 0
    for i in range(n):
        for j in range(i + 1, n):
            dy = sign(true[i] - true[j])
            if dy == 0:
                continue
            pairs += 1
            dx = sign(pred[i] - pred[j])
            if dx == dy:
                concordant += 1
            elif dx == -dy:
                discordant += 1
    return (concordant - discordant) / pairs if pairs else 0.0


def score(
    sets: list[dict],
    pairs: list[dict],
    pred: dict,
    repeated: frozenset | set = frozenset(),
) -> dict:
    """sets: [{"ids": [...], "cycles": [...], "family": str}], pairs: [{"set", "a", "b", ...}]
    (a and b are positions in their set); pred: {id: predicted cycles}; repeated: ids answered
    more than once."""
    kp = [kernel_predictions(s["ids"], pred, repeated) for s in sets]
    kpred = [v for v, _ in kp]
    undecided = sum(1 for _, ok in kp if not ok)
    # N
    acc = 0.0
    by: dict = {}
    for p in pairs:
        s = sets[p["set"]]
        tp = sign(s["cycles"][p["a"]] - s["cycles"][p["b"]])
        pp = sign(kpred[p["set"]][p["a"]] - kpred[p["set"]][p["b"]])
        a = 0.5 if pp == 0 else (1.0 if pp == tp else 0.0)
        acc += a
        for key in ("family", "knob", "tag", "stratum"):
            if key in p:
                cell = by.setdefault(f"{key}:{p[key]}", [0.0, 0])
                cell[0] += a
                cell[1] += 1
    A = acc / len(pairs)
    N = min(1.0, max(0.0, 2 * A - 1))
    # T and K
    gain = room = 0.0
    agreements = []
    fam_terms: dict = {}
    for s, pv in zip(sets, kpred):
        best = min(s["cycles"])
        q = [best / c for c in s["cycles"]]
        qbar = sum(q) / len(q)
        lo = min(pv)
        tied = [qi for qi, v in zip(q, pv) if v == lo]
        pick = sum(tied) / len(tied)
        gain += pick - qbar
        room += 1 - qbar
        k = order_agreement(pv, [float(c) for c in s["cycles"]])
        agreements.append(k)
        f = fam_terms.setdefault(s["family"], {"gain": 0.0, "room": 0.0, "k": []})
        f["gain"] += pick - qbar
        f["room"] += 1 - qbar
        f["k"].append(k)
    T = min(1.0, max(0.0, gain / room)) if room > 0 else 0.0
    K = min(1.0, max(0.0, sum(agreements) / len(agreements)))
    R = round(WEIGHTS["N"] * N + WEIGHTS["T"] * T + WEIGHTS["K"] * K, 9)
    return {
        "reward": R,
        "N": N,
        "T": T,
        "K": K,
        "pair_accuracy": A,
        "pairs": len(pairs),
        "kernels": len(sets),
        "undecided_kernels": undecided,
        "pair_accuracy_by": {k: round(v[0] / v[1], 4) for k, v in sorted(by.items())},
        "pairs_by": {k: v[1] for k, v in sorted(by.items())},
        "by_family": {
            fam: {
                "T": round(v["gain"] / v["room"], 4) if v["room"] else 0.0,
                "K": round(sum(v["k"]) / len(v["k"]), 4),
            }
            for fam, v in sorted(fam_terms.items())
        },
    }
