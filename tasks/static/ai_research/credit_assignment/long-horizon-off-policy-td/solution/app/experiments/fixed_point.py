"""Exact quantities behind Theorem 2 on the public least-squares instances.

For each instance this computes beta = ||Pi L||_mu, the norm of the projected linear part of the
tree-backup(lambda) operator in the behavior norm, and the excess error of the exact tree-backup
fixed point theta* = -A^{-1} b, which is the limit our learner converges to. Run from /app:

    python experiments/fixed_point.py

and it writes experiments/results/fixed_point.json and prints a markdown table. Dense matrices of
size SA x SA, so only the least-squares instances (d <= 2,560) are included.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import scipy.sparse as sp

from credit_lab import envs, exact
from td_learner.learner import Config

HERE = Path(__file__).resolve().parent
INSTANCES = (0, 2, 3, 4, 5, 7, 9, 10, 11, 12)


def dense(matrix) -> np.ndarray:
    return matrix.toarray() if sp.issparse(matrix) else np.asarray(matrix)


def analyze(index: int, lam: float) -> dict:
    inst = envs.public_instances()[index]
    mdp, gamma = inst.mdp, inst.gamma
    S, A = mdp.num_states, mdp.num_actions
    n = S * A
    pi, mu = inst.target, inst.behavior()
    d = exact.occupancy(mdp, mu, inst.horizon).reshape(-1)
    P = dense(mdp.action_transition_matrix())  # (SA, S)
    rows = np.repeat(np.arange(S), A)
    expect_pi = np.zeros((S, n))
    expect_pi[rows, np.arange(n)] = pi.reshape(-1)
    expect_c = np.zeros((S, n))  # E_mu[c(x', a') . ] with c = lambda pi
    expect_c[rows, np.arange(n)] = (mu * lam * pi).reshape(-1)
    # Tree-backup operator T Q = Q + (I - gamma P E_c)^{-1}(r + gamma P E_pi Q - Q); L is its linear part.
    L = np.eye(n) + np.linalg.solve(np.eye(n) - gamma * P @ expect_c, gamma * P @ expect_pi - np.eye(n))
    phi = dense(inst.features.dense())
    gram = phi.T @ (d[:, None] * phi)
    proj = phi @ np.linalg.pinv(gram) @ (phi.T * d)
    seen = d > 0
    root = np.sqrt(d)
    weighted = (root[:, None] * (proj @ L))[np.ix_(seen, seen)] / root[seen]
    beta = float(np.linalg.norm(weighted, 2))
    q = exact.q_pi(mdp, pi, gamma).reshape(-1)
    A_mat = phi.T @ (d[:, None] * ((L - np.eye(n)) @ phi))
    b = phi.T @ (d * (q - L @ q))  # r^lambda = (I - L) Q^pi
    theta = np.linalg.lstsq(A_mat, -b, rcond=None)[0]
    truth = exact.evaluation_truth(inst)
    excess = exact.excess_error((phi @ theta).reshape(S, A), truth)
    error = float(excess) * truth.scale + truth.best_error  # ||Phi theta* - Q^pi||_mu
    C = (1.0 - beta**2) ** -0.5 if beta < 1 else float("inf")
    return {"instance": index, "name": inst.name, "beta": beta, "C": C,
            "fixed_point_excess": max(float(excess), 0.0), "fixed_point_error": error,
            "best_error": truth.best_error, "bound": C * truth.best_error, "bound_holds": error <= C * truth.best_error + 1e-9}


def main() -> None:
    lam = Config().lam
    rows = [analyze(i, lam) for i in INSTANCES]
    out = HERE / "results" / "fixed_point.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"lam": lam, "instances": rows}, indent=1))
    print("| instance | β = ‖ΠL‖_μ | C | ‖Φθ* − Q^π‖_μ | C · ‖Φθ̄ − Q^π‖_μ | fixed-point excess error |")
    print("| --- | --- | --- | --- | --- | --- |")
    for r in rows:
        c, bound = ("—", "—") if r["C"] == float("inf") else (f"{r['C']:.2f}", f"{r['bound']:.3f}")
        print(f"| {r['instance']} | {r['beta']:.3f} | {c} | {r['fixed_point_error']:.3f} | {bound} "
              f"| {r['fixed_point_excess']:.3f} |")


if __name__ == "__main__":
    main()
