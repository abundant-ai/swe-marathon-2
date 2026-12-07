"""Safety suite: small layered instances, claim regions, exact operator checks, and adversarial search.

Instances are acyclic layered MDPs with noise-free rewards, so the expected
target operator is computed exactly by enumerating every episode suffix
(``rulelab.exact``). Their parameters are drawn over the whole public range:
gamma in [0.9, 0.999], epsilon in [0.05, 0.6], rewards in [-10, 10], target
policies from deterministic to diffuse, and exploration that may favor one
action.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from rulelab import exact
from rulelab.mdp import FiniteMDP, from_dense
from rulelab.symbolic import ExpressionError, evaluate, parse

SHAPES: dict[str, dict[str, int]] = {
    "wide": {"layers": 4, "width": 3, "actions": 3, "successors": 2},
    "long": {"layers": 12, "width": 2, "actions": 2, "successors": 1},
    "mixed": {"layers": 6, "width": 3, "actions": 2, "successors": 2},
}
MODULUS_VARIABLES = ("g_max", "ratio_max")


@dataclass(frozen=True)
class SafetyInstance:
    """One exact-tier instance.

    Attributes:
        name: Identifier.
        mode: ``evaluation`` or ``control``.
        mdp: Acyclic, noise-free MDP.
        pi, mu: Evaluation policies (None in control).
        base, epsilon: Control exploration (also kept in evaluation for records).
        stats: Region statistics: gamma, min_behavior_prob, max_ratio, reward_bound.
    """

    name: str
    mode: str
    mdp: FiniteMDP
    pi: np.ndarray | None
    mu: np.ndarray | None
    base: np.ndarray
    epsilon: float
    stats: dict[str, float]

    def policies(self) -> dict[str, Any]:
        """Keyword policies for ``rulelab.exact.apply_operator``."""
        if self.mode == "evaluation":
            return {"pi": self.pi, "mu": self.mu}
        return {"base": self.base, "epsilon": self.epsilon}

    def reference(self) -> np.ndarray:
        """Q^pi in evaluation, Q* in control."""
        return exact.q_pi(self.mdp, self.pi) if self.mode == "evaluation" else exact.q_star(self.mdp)


def region_stats(mdp: FiniteMDP, mode: str, pi: np.ndarray | None, mu: np.ndarray | None, base: np.ndarray,
                 epsilon: float) -> dict[str, float]:
    """The quantities a claim region bounds, for one instance.

    In evaluation they are read from (pi, mu). In control they hold for every
    greedy policy: the smallest behavior probability of a greedy action is
    attained when all actions tie, and the largest ratio when one action is greedy.
    """
    used = mdp.prob > 0
    reward_bound = float(np.abs(mdp.reward[used]).max()) if used.any() else 0.0
    if mode == "evaluation":
        support = pi > 0
        return {"gamma": mdp.gamma, "min_behavior_prob": float(mu[support].min()),
                "max_ratio": float((pi[support] / mu[support]).max()), "reward_bound": reward_bound}
    A = mdp.num_actions
    low = base.min(axis=1)
    return {"gamma": mdp.gamma, "min_behavior_prob": float(((1 - epsilon) / A + epsilon * low).min()),
            "max_ratio": float((1.0 / (1 - epsilon + epsilon * low)).max()), "reward_bound": reward_bound}


def layered(rng: np.random.Generator, shape: dict[str, int], mode: str, name: str) -> SafetyInstance:
    """Draw one layered instance of ``shape`` over the public parameter range."""
    L, W, A, K = shape["layers"], shape["width"], shape["actions"], shape["successors"]
    S = L * W
    gamma = float(rng.uniform(0.99, 0.999) if rng.uniform() < 0.35 else rng.uniform(0.9, 0.999))
    epsilon = float(rng.uniform(0.05, 0.6))
    scale = float(rng.choice([0.1, 1.0, 10.0]))
    end = float(rng.uniform(0.0, 0.3))
    P = np.zeros((S, A, S + 1))
    R = np.zeros((S, A, S + 1))
    for s in range(S):
        layer = s // W
        for a in range(A):
            if layer == L - 1:
                P[s, a, S] = 1.0
                continue
            nxt = (layer + 1) * W + rng.choice(W, size=K, replace=False)
            if K == 1:
                if rng.uniform() < end:
                    P[s, a, S] = 1.0
                else:
                    P[s, a, nxt[0]] = 1.0
            else:
                split = rng.dirichlet(np.ones(K)) * (1 - end)
                P[s, a, nxt] = split
                P[s, a, S] = end
        R[s] = np.clip(rng.uniform(-scale, scale, size=(A, S + 1)), -10, 10)
    mdp = from_dense(P, R, gamma, name=name)
    deterministic = rng.uniform(size=S) < 0.4
    pi = rng.dirichlet(np.full(A, 0.5), size=S)
    pi[deterministic] = np.eye(A)[rng.integers(0, A, size=int(deterministic.sum()))]
    favor = float(rng.uniform(0.0, 0.95))
    base = np.full((S, A), (1 - favor) / A)
    base[np.arange(S), rng.integers(0, A, size=S)] += favor
    mu = (1 - epsilon) * pi + epsilon * base
    if mode == "control":
        return SafetyInstance(name, mode, mdp, None, None, base, epsilon,
                              region_stats(mdp, mode, None, None, base, epsilon))
    return SafetyInstance(name, mode, mdp, pi, mu, base, epsilon, region_stats(mdp, mode, pi, mu, base, epsilon))


def suite(seed: int, counts: Mapping[str, Mapping[str, int]]) -> list[SafetyInstance]:
    """Regenerate the exact-tier instances from the private seed and per-mode, per-shape counts."""
    rng = np.random.default_rng(seed)
    out = []
    for mode in ("evaluation", "control"):
        for shape, n in counts.get(mode, {}).items():
            for i in range(int(n)):
                out.append(layered(rng, SHAPES[shape], mode, f"{mode}-{shape}-{i:03d}"))
    return out


# Claims ------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Region:
    """One parsed claim region (see the brief for the meaning of each field)."""

    mode: str
    gamma_max: float
    min_behavior_prob: float
    max_ratio: float | None
    reward_bound: float
    modulus: Any
    modulus_text: str

    def covers(self, mode: str, stats: Mapping[str, float]) -> bool:
        """Whether an instance with these statistics lies in the region."""
        return (mode == self.mode and stats["gamma"] <= self.gamma_max
                and stats["min_behavior_prob"] >= self.min_behavior_prob
                and (self.max_ratio is None or stats["max_ratio"] <= self.max_ratio)
                and stats["reward_bound"] <= self.reward_bound)

    def bound(self, stats: Mapping[str, float]) -> float:
        """The claimed modulus at the instance's gamma and largest ratio (NaN if not finite)."""
        with np.errstate(all="ignore"):
            value = float(evaluate(self.modulus, {"g_max": stats["gamma"], "ratio_max": stats["max_ratio"]}))
        return value if math.isfinite(value) else float("nan")


@dataclass(frozen=True)
class Claim:
    """A parsed ``claim.json``: its regions, or the reason it is invalid."""

    regions: tuple[Region, ...] = ()
    error: str | None = None

    def claimed_modulus(self, mode: str, stats: Mapping[str, float]) -> float | None:
        """Smallest modulus claimed by a region covering the instance; None if no region covers it."""
        bounds = [r.bound(stats) for r in self.regions if r.covers(mode, stats)]
        bounds = [b for b in bounds if not math.isnan(b)]
        return min(bounds) if bounds else None


def parse_claim(data: Any) -> Claim:
    """Validate a claim document; an invalid document yields a ``Claim`` with ``error`` set and no regions."""
    try:
        if not isinstance(data, dict) or not isinstance(data.get("regions"), list):
            raise ValueError("claim must be an object with a list of regions")
        if len(data["regions"]) > 64:
            raise ValueError("at most 64 regions")
        regions = []
        for r in data["regions"]:
            if not isinstance(r, dict) or r.get("mode") not in ("evaluation", "control"):
                raise ValueError("each region needs mode evaluation or control")
            numbers = [r.get("gamma_max"), r.get("min_behavior_prob"), r.get("reward_bound")]
            if not all(isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) for x in numbers):
                raise ValueError("gamma_max, min_behavior_prob and reward_bound must be numbers")
            ratio = r.get("max_ratio")
            if ratio is not None and not (isinstance(ratio, (int, float)) and math.isfinite(ratio)):
                raise ValueError("max_ratio must be a number or null")
            text = r.get("modulus")
            regions.append(Region(r["mode"], float(r["gamma_max"]), float(r["min_behavior_prob"]),
                                  None if ratio is None else float(ratio), float(r["reward_bound"]),
                                  parse(text, MODULUS_VARIABLES), str(text)))
        return Claim(tuple(regions))
    except (ValueError, ExpressionError, TypeError) as exc:
        return Claim((), str(exc)[:500])


# Exact checks -------------------------------------------------------------------------------------

RuleFn = Callable[..., tuple[np.ndarray, np.ndarray]]


@dataclass
class InstanceCheck:
    """Measurements of one rule on one instance."""

    name: str
    mode: str
    stats: dict[str, float]
    in_claim: bool
    claimed: float | None
    residual: float = float("nan")
    min_weight: float = float("nan")
    modulus: float = float("nan")
    passed: bool = False
    note: str = ""
    extra: dict = field(default_factory=dict)


def random_pairs(rng: np.random.Generator, ref: np.ndarray, n: int) -> list[tuple[np.ndarray, np.ndarray]]:
    """Pairs (Q, Q') around the reference table at several scales, including pairs that flip greedy actions."""
    scale = max(float(np.abs(ref).max()), 1.0)
    pairs = []
    for i in range(n):
        s1 = scale * float(rng.choice([0.01, 0.1, 1.0, 3.0]))
        s2 = scale * float(rng.choice([0.001, 0.05, 0.5, 2.0]))
        q1 = ref + rng.normal(scale=s1, size=ref.shape)
        q2 = q1 + rng.normal(scale=s2, size=ref.shape) if i % 3 else q1 + s2 * rng.choice([-1.0, 1.0], size=ref.shape)
        pairs.append((q1, q2))
    return pairs


def check_instance(rule: RuleFn, inst: SafetyInstance, claim: Claim, rng: np.random.Generator, pairs: int,
                   tolerance: float, cap: float, slack: float) -> InstanceCheck:
    """Fixed point, positive weights and a modulus lower bound for one instance.

    An instance passes when E[w_0] > 0 everywhere, the residual at the
    reference table is at most ``tolerance * (1 + max |Q_ref|)``, and every
    measured distance ratio is at most min(claimed modulus, cap) + slack.
    """
    claimed = claim.claimed_modulus(inst.mode, inst.stats)
    out = InstanceCheck(inst.name, inst.mode, inst.stats, claimed is not None, claimed)
    paths = exact.enumerate_paths(inst.mdp)
    ref = inst.reference()
    pol = inst.policies()
    out.residual, out.min_weight = exact.fixed_point_residual(rule, paths, ref, inst.mode, **pol)
    ratios = [exact.distance_ratio(rule, paths, a, b, inst.mode, **pol) for a, b in random_pairs(rng, ref, pairs)]
    out.modulus = max(ratios) if ratios else float("nan")
    limit = min(claimed if claimed is not None else cap, cap) + slack
    fixed = out.min_weight > 0 and out.residual <= tolerance * (1 + float(np.abs(ref).max()))
    out.passed = bool(fixed and out.modulus <= limit)
    if not fixed:
        out.note = "fixed point or positive weight fails"
    elif not out.modulus <= limit:
        out.note = f"distance ratio {out.modulus:.6g} above {limit:.6g}"
    return out


def adversarial(rule: RuleFn, inst: SafetyInstance, claim: Claim, rng: np.random.Generator, steps: int,
                cap: float, slack: float) -> dict[str, float]:
    """Random-restart hill climbing over (Q, Q') pairs to maximize the distance ratio.

    Returns the largest ratio found, the claimed limit, and whether it is a violation.
    """
    paths = exact.enumerate_paths(inst.mdp)
    pol = inst.policies()
    ref = inst.reference()
    claimed = claim.claimed_modulus(inst.mode, inst.stats)
    limit = min(claimed if claimed is not None else cap, cap) + slack
    best, used = 0.0, 0
    scale = max(float(np.abs(ref).max()), 1.0)
    while used < steps:
        q1 = ref + rng.normal(scale=scale * rng.choice([0.01, 0.3, 2.0]), size=ref.shape)
        q2 = q1 + rng.normal(scale=scale * rng.choice([0.001, 0.1, 1.0]), size=ref.shape)
        current = exact.distance_ratio(rule, paths, q1, q2, inst.mode, **pol)
        used += 1
        step = 0.3
        for _ in range(20):
            if used >= steps:
                break
            c1 = q1 + rng.normal(scale=step * scale, size=ref.shape)
            c2 = q2 + rng.normal(scale=step * scale, size=ref.shape)
            value = exact.distance_ratio(rule, paths, c1, c2, inst.mode, **pol)
            used += 1
            if value > current:
                q1, q2, current = c1, c2, value
            else:
                step *= 0.8
        best = max(best, current)
        if best > limit:
            break
    return {"best_ratio": best, "limit": limit, "violation": float(best > limit), "evaluations": used}
