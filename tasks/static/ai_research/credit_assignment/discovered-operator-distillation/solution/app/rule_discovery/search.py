"""Search small acyclic MDPs for unsafety and write ``safety/counterexamples.json``.

For each rule, draw random instances, compute the exact linear map of the
expected operator, and keep the instance whose sup-norm Lipschitz constant is
largest. A constant above 1 gives an expansion case: Q = 0 and Q' = the sign
pattern of the worst row. Cases are recomputed with ``rulelab.exact.check_case``
before they are written.

    python -m rule_discovery.search
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
from rulelab import exact

import rule_discovery
from rule_discovery.evaluate import linear_map, small_instance

OUT = Path(__file__).with_name("safety") / "counterexamples.json"


def entry(rule: str, mdp, pi: np.ndarray, mu: np.ndarray, q2: np.ndarray) -> dict:
    """A counterexample in the file format."""
    P = mdp.dense_transitions()
    S, A, K = mdp.next_state.shape
    R = np.zeros_like(P)
    slot = np.where(mdp.next_state < 0, S, mdp.next_state)
    for k in range(K):
        R[np.arange(S)[:, None], np.arange(A)[None, :], slot[:, :, k]] = mdp.reward[:, :, k]
    return {"rule": rule, "kind": "expansion", "mode": "evaluation", "gamma": mdp.gamma,
            "transitions": P.tolist(), "rewards": R.tolist(), "pi": pi.tolist(), "mu": mu.tolist(),
            "q": np.zeros_like(q2).tolist(), "q2": q2.tolist()}


def search(name: str, fn, tries: int, rng: np.random.Generator, keep: int) -> list[dict]:
    """Up to ``keep`` distinct expansion cases for one rule, the largest first."""
    found = []
    for _ in range(tries):
        layers = int(rng.integers(2, 4))
        mdp, pi, mu = small_instance(rng, float(rng.uniform(0.95, 0.999)), layers=layers, width=2,
                                     actions=int(rng.integers(2, 4)))
        # Deterministic targets with low behavior probability on the target action stress the traces.
        pi = np.eye(pi.shape[1])[rng.integers(0, pi.shape[1], size=pi.shape[0])]
        eps = float(rng.uniform(0.3, 0.6))
        mu = (1 - eps) * pi + eps * rng.dirichlet(np.ones(pi.shape[1]), size=pi.shape[0])
        paths = exact.enumerate_paths(mdp)
        M = linear_map(fn, paths, pi.shape, pi, mu)
        sums = np.abs(M).sum(axis=1)
        row = int(sums.argmax())
        if sums[row] > 1 + 1e-4:
            found.append((float(sums[row]), entry(name, mdp, pi, mu, np.sign(M[row]).reshape(pi.shape))))
    found.sort(key=lambda t: -t[0])
    out = []
    for ratio, case in found[:keep]:
        check = exact.check_case(exact.parse_case(case), fn)
        if check.holds:
            case["note"] = f"distance ratio {check.measure:.4f}"
            out.append(case)
    return out


def control_search(fn, tries: int, rng: np.random.Generator, keep: int) -> list[dict]:
    """Expansion cases of the safe operator in control mode (outside its evaluation-only claim).

    In control the target policy is greedy in the table being mapped, so two tables that differ by a small
    amount across a greedy tie switch the traces and the bootstrap action: the operator is discontinuous.
    """
    found = []
    for _ in range(tries):
        mdp, pi, _ = small_instance(rng, float(rng.uniform(0.95, 0.999)), layers=3, width=2, actions=2)
        eps = float(rng.uniform(0.2, 0.6))
        base = rng.dirichlet(np.ones(2), size=mdp.num_states)
        paths = exact.enumerate_paths(mdp)
        Q = np.round(rng.normal(size=(mdp.num_states, 2)), 3)
        s = int(rng.integers(0, mdp.num_states // 2))
        Q[s, 1] = Q[s, 0]
        Q2 = Q.copy()
        Q2[s, 0] += 0.01
        ratio = exact.distance_ratio(fn, paths, Q, Q2, "control", base=base, epsilon=eps)
        if ratio > 1 + 1e-3:
            case = entry("safe", mdp, pi, pi, Q2)
            case.update(mode="control", epsilon=eps, base=base.tolist(), q=Q.tolist(), q2=Q2.tolist())
            del case["pi"], case["mu"]
            found.append((ratio, case))
    found.sort(key=lambda t: -t[0])
    out = []
    for _, case in found[:keep]:
        check = exact.check_case(exact.parse_case(case), fn)
        if check.holds:
            case["note"] = f"distance ratio {check.measure:.4f}"
            out.append(case)
    return out


def main() -> None:
    """Search the learned rule and the faithful operator in evaluation, and the safe operator in control."""
    rng = np.random.default_rng(0)
    learned = rule_discovery.make_learned_rule()
    faithful = rule_discovery.faithful_operator()
    cases = search("learned", learned.targets, 300, rng, 10) + search("faithful", faithful.targets, 300, rng, 10)
    cases += control_search(rule_discovery.safe_operator().targets, 100, rng, 5)
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps({"cases": cases}))
    print(f"wrote {len(cases)} cases to {OUT}")


if __name__ == "__main__":
    main()
