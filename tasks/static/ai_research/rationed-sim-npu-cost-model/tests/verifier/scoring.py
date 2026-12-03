"""Reward from predicted and true cycle counts.

R = 0.7 N + 0.2 T + 0.1 K, every term in [0, 1], with fixed denominators:
- N, decisions between two schedules of one kernel one setting apart: per pair 1 when the
  predicted order matches the true order, 1/2 when the two predictions are equal, 0 otherwise;
  A is the mean over all pairs and N = clip(2A - 1, 0, 1).
- T, picking the fastest of a kernel's candidates: q(s) = best true cycles / true cycles of s;
  the pick is the predicted minimum (a tie at the minimum earns the mean q of the tied
  candidates); T = clip(sum(q(pick) - mean q) / sum(1 - mean q), 0, 1) over all kernels.
- K, ordering whole candidate lists: Kendall's tau-b between predicted and true cycles per
  kernel (0 when either side is constant); K = clip(mean over kernels, 0, 1).

A prediction that is missing, not a number, not finite or not positive counts as one value larger
than every valid prediction of its kernel (all such predictions tie with each other).
"""

from __future__ import annotations

import math

WEIGHTS = {"N": 0.7, "T": 0.2, "K": 0.1}


def valid(v) -> bool:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return False
    try:
        f = float(v)  # an integer too large for a float is not a valid prediction
    except (OverflowError, ValueError):
        return False
    return math.isfinite(f) and f > 0


def kernel_predictions(ids: list[str], pred: dict) -> list[float]:
    vals = [pred.get(i) for i in ids]
    good = [float(v) for v in vals if valid(v)]
    worst = (max(good) * 2.0 + 1.0) if good else 1.0
    return [float(v) if valid(v) else worst for v in vals]


def sign(x: float) -> int:
    return (x > 0) - (x < 0)


def kendall_tau_b(x: list[float], y: list[float]) -> float:
    n = len(x)
    concordant = discordant = tie_x = tie_y = 0
    for i in range(n):
        for j in range(i + 1, n):
            dx = sign(x[i] - x[j])
            dy = sign(y[i] - y[j])
            if dx == 0 and dy == 0:
                continue
            if dx == 0:
                tie_x += 1
            elif dy == 0:
                tie_y += 1
            elif dx == dy:
                concordant += 1
            else:
                discordant += 1
    denom = math.sqrt(
        (concordant + discordant + tie_x) * (concordant + discordant + tie_y)
    )
    if denom == 0:
        return 0.0
    return (concordant - discordant) / denom


def score(sets: list[dict], pairs: list[dict], pred: dict) -> dict:
    """sets: [{"ids": [...], "cycles": [...], "family": str}], pairs: [{"set", "a", "b", ...}]
    (a and b are positions in their set); pred: {id: predicted cycles}."""
    kpred = [kernel_predictions(s["ids"], pred) for s in sets]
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
    taus = []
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
        tau = kendall_tau_b(pv, [float(c) for c in s["cycles"]])
        taus.append(tau)
        f = fam_terms.setdefault(s["family"], {"gain": 0.0, "room": 0.0, "tau": []})
        f["gain"] += pick - qbar
        f["room"] += 1 - qbar
        f["tau"].append(tau)
    T = min(1.0, max(0.0, gain / room)) if room > 0 else 0.0
    K = min(1.0, max(0.0, sum(taus) / len(taus)))
    R = round(WEIGHTS["N"] * N + WEIGHTS["T"] * T + WEIGHTS["K"] * K, 9)
    return {
        "reward": R,
        "N": N,
        "T": T,
        "K": K,
        "pair_accuracy": A,
        "pairs": len(pairs),
        "kernels": len(sets),
        "pair_accuracy_by": {k: round(v[0] / v[1], 4) for k, v in sorted(by.items())},
        "pairs_by": {k: v[1] for k, v in sorted(by.items())},
        "by_family": {
            fam: {
                "T": round(v["gain"] / v["room"], 4) if v["room"] else 0.0,
                "K": round(sum(v["tau"]) / len(v["tau"]), 4),
            }
            for fam, v in sorted(fam_terms.items())
        },
    }
