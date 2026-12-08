"""Exact fixed-point residuals and sup-norm moduli of the three rules and two references on small MDPs.

Evaluation mode: random acyclic layered MDPs (3 layers of 2 states, 2-3 actions), random target policies,
epsilon-soft behavior, and random termination before the last layer. Control mode: the same MDPs with greedy
targets; the pairwise ratio is measured on tables that differ by 1e-3 across a greedy tie, where the operator
is discontinuous, and the ratio ||T Q - Q*|| / ||Q - Q*|| on random tables. Writes ``results/safety.json``.

    python experiments/safety_table.py      # about 3 minutes on one CPU core
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
from rulelab import exact
from rulelab.mdp import epsilon_soft, greedy
from rulelab.references import symbolic_reference

import rule_discovery
from rule_discovery.evaluate import modulus, small_instance

HERE = Path(__file__).resolve().parent


def control_ratio(fn, mdp, base: np.ndarray, eps: float, rng: np.random.Generator, tries: int = 40) -> float:
    """Largest ||T Q - T Q'|| / ||Q - Q'|| found over pairs that differ slightly around a greedy tie."""
    paths = exact.enumerate_paths(mdp)
    worst = 0.0
    for _ in range(tries):
        Q = rng.normal(size=(mdp.num_states, mdp.num_actions))
        s = rng.integers(mdp.num_states)
        Q[s, 1] = Q[s, 0]
        Q2 = Q.copy()
        Q2[s, 0] += 1e-3
        ratio = exact.distance_ratio(fn, paths, Q, Q2, "control", base=base, epsilon=eps)
        worst = max(worst, ratio)
    return worst


def toward_optimum(fn, mdp, base: np.ndarray, eps: float, rng: np.random.Generator, tries: int = 20) -> float:
    """Largest ||T Q - Q*|| / ||Q - Q*|| in control over random tables Q (the Munos et al. style bound)."""
    paths = exact.enumerate_paths(mdp)
    qstar = exact.q_star(mdp)
    worst = 0.0
    for _ in range(tries):
        Q = qstar + rng.normal(size=qstar.shape) * float(rng.choice([0.01, 0.1, 1.0]))
        out = exact.apply_operator(fn, paths, Q, "control", base=base, epsilon=eps)
        worst = max(worst, float(np.abs(out.value - qstar).max() / np.abs(Q - qstar).max()))
    return worst


def main() -> None:
    """Measure and write the table."""
    rng = np.random.default_rng(0)
    rules = {"learned": rule_discovery.make_learned_rule().targets,
             "faithful": rule_discovery.faithful_operator().targets,
             "safe": rule_discovery.safe_operator().targets,
             "retrace(1)": symbolic_reference("retrace", lam=1.0).targets,
             "q_lambda(1)": symbolic_reference("q_lambda", lam=1.0).targets}
    rows = {name: {"residual": [], "modulus": [], "gamma": [], "control_ratio": [],
                    "toward_optimum": [], "control_gamma": []} for name in rules}
    for i in range(30):
        gamma = float(rng.uniform(0.9, 0.999))
        mdp, pi, mu = small_instance(rng, gamma, layers=3, width=2, actions=int(rng.integers(2, 4)),
                                     end=float(rng.uniform(0, 0.3)))
        pi = np.where(rng.random(pi.shape[0])[:, None] < 0.4, np.eye(pi.shape[1])[rng.integers(0, pi.shape[1],
                                                                                            pi.shape[0])], pi)
        eps = float(rng.uniform(0.05, 0.6))
        base = rng.dirichlet(np.ones(pi.shape[1]), size=pi.shape[0])
        mu = epsilon_soft(pi, base, eps)
        for name, fn in rules.items():
            residual, mod = modulus(fn, mdp, pi, mu)
            rows[name]["residual"].append(residual)
            rows[name]["modulus"].append(mod)
            rows[name]["gamma"].append(gamma)
            if i < 10:
                rows[name]["control_ratio"].append(control_ratio(fn, mdp, base, eps, rng))
                rows[name]["toward_optimum"].append(toward_optimum(fn, mdp, base, eps, rng))
                rows[name]["control_gamma"].append(gamma)
    summary = {}
    for name, r in rows.items():
        excess = np.asarray(r["modulus"]) - np.asarray(r["gamma"])
        summary[name] = {"max_residual": float(np.max(r["residual"])), "max_modulus": float(np.max(r["modulus"])),
                         "max_modulus_minus_gamma": float(excess.max()),
                         "share_modulus_above_1": float(np.mean(np.asarray(r["modulus"]) > 1)),
                         "max_control_ratio": float(np.max(r["control_ratio"])),
                         "max_toward_optimum_minus_gamma": float(np.max(np.asarray(r["toward_optimum"])
                                                                        - np.asarray(r["control_gamma"])))}
        print(name, {k: round(v, 4) for k, v in summary[name].items()})
    (HERE / "results").mkdir(exist_ok=True)
    (HERE / "results" / "safety.json").write_text(json.dumps({"summary": summary, "rows": rows}, indent=1))


if __name__ == "__main__":
    main()
