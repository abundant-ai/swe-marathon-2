"""Distill the learned trace network into a closed-form trace expression.

The learned rule's only learned part is its trace coefficient c(pi, mu), so
distillation fits that function. Each candidate form below is a
``rulelab.symbolic`` expression with free constants ``k0, k1, ...``; the
constants are fitted by least squares on features drawn the way the learner
sees them (the action probabilities of epsilon-soft behavior policies and the
target policies of the training families). The form with the best weighted
R^2 wins and is written to ``distilled.json``.

    python -m rule_discovery.distill
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import numpy as np
from rulelab.symbolic import evaluate, parse
from scipy.optimize import least_squares

from rule_discovery import model
from rule_discovery.features import features

FORMS = {
    "constant": "k0",
    "affine_policies": "clip(k0 + k1 * pi + k2 * mu, 0, 1.5)",
    "quadratic_policies": "clip(k0 + k1 * pi + k2 * mu + k3 * pi * mu + k4 * pi * pi + k5 * mu * mu, 0, 1.5)",
    "policies_log_ratio": "clip(k0 + k1 * pi + k2 * mu + k3 * clip(log(pi / mu), -6, 6) + k4 * pi * mu, 0, 1.5)",
    "truncated_ratio": "min(k0, k1 * min(1, pi / mu))",
    "affine_ratio": "clip(k0 + k1 * min(1, pi / mu), 0, k2)",
    "power_ratio": "clip(k0 * exp(k1 * log(pi / mu)), 0, k2)",
    "saturating_ratio": "k0 * (pi / mu) / (k1 + pi / mu)",
}
OUT = Path(__file__).with_name("distilled.json")


def sample_inputs(n: int, rng: np.random.Generator) -> dict[str, np.ndarray]:
    """Step inputs (pi, mu, g) as they occur under epsilon-soft behavior of 2-8 actions."""
    A = rng.integers(2, 9, size=n)
    eps = rng.uniform(0.05, 0.6, size=n)
    greedy_target = rng.random(n) < 0.5
    pi = np.where(greedy_target, (rng.random(n) < 1.0 / A).astype(float), rng.dirichlet(np.ones(2), size=n)[:, 0])
    pi = np.where(greedy_target & (rng.random(n) < 0.5), 1.0, pi)
    base = rng.uniform(0.2, 1.8, size=n) / A
    mu = (1 - eps) * pi + eps * base
    g = rng.choice([0.9, 0.95, 0.99, 0.995, 0.999], size=n)
    return {"pi": pi, "mu": np.maximum(mu, 1e-4), "g": g}


def substitute(form: str, k: np.ndarray, digits: int | None = None) -> str:
    """The form with each constant ``ki`` replaced by its value, optionally rounded."""
    def value(m: re.Match) -> str:
        x = float(k[int(m.group(1))])
        return repr(round(x, digits) if digits is not None else x)
    return re.sub(r"\bk(\d)\b", value, form)


def fit(form: str, inputs: dict[str, np.ndarray], target: np.ndarray) -> tuple[np.ndarray, float]:
    """Fitted constants and R^2 for one form."""
    count = len(set(re.findall(r"\bk\d\b", form)))

    def residual(k: np.ndarray) -> np.ndarray:
        expr = parse(substitute(form, k), ["pi", "mu", "g"])
        with np.errstate(all="ignore"):
            out = np.broadcast_to(evaluate(expr, inputs), target.shape)
        return np.nan_to_num(out - target, nan=10.0, posinf=10.0, neginf=-10.0)

    best = None
    for start in ([1.0] * count, [0.5] * count, [0.9, 0.05, 0.05, 0.0, 0.0, 0.0][:count], [1.2, 0.5, 1.5, 0.0, 0.0, 0.0][:count]):
        sol = least_squares(residual, np.asarray(start, dtype=float), method="trf", max_nfev=400)
        if best is None or sol.cost < best.cost:
            best = sol
    sse = float((residual(best.x) ** 2).sum())
    sst = float(((target - target.mean()) ** 2).sum())
    return best.x, 1.0 - sse / max(sst, 1e-12)


def distill(theta: np.ndarray, n: int = 20_000, seed: int = 0) -> dict:
    """Fit every form and return the summary written to ``distilled.json``."""
    rng = np.random.default_rng(seed)
    inputs = sample_inputs(n, rng)
    target = model.trace(theta, features(inputs["pi"], inputs["mu"]))
    results = {}
    for name, form in FORMS.items():
        k, r2 = fit(form, inputs, target)
        results[name] = {"expression": substitute(form, k, 5), "r2": r2}
        print(f"{name}: R^2 {r2:.4f}  {results[name]['expression']}")
    winner = max(results, key=lambda name: results[name]["r2"])
    return {"trace": results[winner]["expression"], "form": winner, "r2": results[winner]["r2"],
            "candidates": results, "samples": n}


def main() -> None:
    """Distill the saved network."""
    summary = distill(model.load().theta)
    OUT.write_text(json.dumps(summary, indent=1))
    print(f"chose {summary['form']} (R^2 {summary['r2']:.4f}); wrote {OUT}")


if __name__ == "__main__":
    main()
