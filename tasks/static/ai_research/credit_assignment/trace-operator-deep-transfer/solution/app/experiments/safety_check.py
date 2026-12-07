"""Exact contraction check of the budgeted operator on random small MDPs, by enumerating every window.

    python experiments/safety_check.py --mdps 20 --out experiments/results/safety.json

For each MDP (3 layers of 2 states, 3 actions, random π and μ), R Q is computed
exactly for every start pair, and the ratio ‖R Q1 − R Q2‖∞ / ‖Q1 − Q2‖∞ is
measured on random pairs and on the pair that differs by sign(π − μ).
"""

from __future__ import annotations

import argparse
import itertools
import json
from pathlib import Path

import jax
import numpy as np
from credit_lab.operators import make_reference
from credit_lab.tabular import q_values
from credit_lab.tabular.mdp import TabularMDP
from credit_lab.types import Batch, EnvSpec

from trace_op import make_operator


def random_mdp(rng, width=2, depth=3, A=3):
    S = width * depth
    nxt = np.array([[(min(s // width + 1, depth - 1)) * width + rng.integers(width, size=2) for _ in range(A)]
                    for s in range(S)], np.int32)
    probs = rng.dirichlet(np.ones(2), size=(S, A))
    rewards = rng.normal(size=(S, A, 2))
    terminal = np.zeros((S, A, 2), bool)
    terminal[(depth - 1) * width:] = True
    pi = rng.dirichlet(np.ones(A) * 0.5, size=S)
    mu = rng.dirichlet(np.ones(A) * 0.5, size=S) * 0.9 + 0.1 / A
    return TabularMDP(nxt, probs, rewards, terminal, np.full(S, 1 / S)), pi, mu, depth


def windows(mdp, mu, depth):
    """Every path from each start pair until termination, with its probability under μ."""
    S, A = mu.shape

    def extend(xs, acts, rs, w):
        x, a = xs[-1], acts[-1]
        for j in range(2):
            p = mdp.next_probs[x, a, j]
            if p <= 0:
                continue
            nx, r = int(mdp.next_states[x, a, j]), mdp.rewards[x, a, j]
            if mdp.terminal[x, a, j]:
                yield xs + [nx], acts, rs + [r], w * p
            else:
                for b in range(A):
                    if mu[nx, b] > 0:
                        yield from extend(xs + [nx], acts + [b], rs + [r], w * p * mu[nx, b])

    return [(x0, a0, path) for x0, a0 in itertools.product(range(S), range(A))
            for path in extend([x0], [a0], [], 1.0)]


def apply(op, wins, q, pi, mu, gamma, S, A):
    T = max(len(p[2]) for _, _, p in wins)
    B = len(wins)
    st = np.zeros((B, T + 1), int)
    ac = np.zeros((B, T), np.int32)
    rw, mask = np.zeros((B, T)), np.zeros((B, T), bool)
    for i, (_, _, (xs, acts, rs, _)) in enumerate(wins):
        n = len(rs)
        st[i, :n + 1] = xs
        st[i, n + 1:] = xs[-1]
        ac[i, :len(acts)] = acts
        rw[i, :n] = rs
        mask[i, :n] = True
    term = np.zeros((B, T), bool)
    for i, (_, _, (xs, acts, rs, _)) in enumerate(wins):
        term[i, len(rs) - 1] = True
    disc = np.where(mask & ~term, gamma, 0.0)
    eye = np.eye(S)
    batch = Batch(eye[st], eye[st], q[st], pi[st], mu[st], ac, rw, disc, mask)
    key = jax.random.PRNGKey(0)
    g = np.asarray(op.targets(op.init(key), jax.tree.map(np.asarray, batch)))[:, 0]
    out = np.zeros((S, A))
    for (x0, a0, (_, _, _, w)), value in zip(wins, g, strict=True):
        out[x0, a0] += w * value
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mdps", type=int, default=20)
    parser.add_argument("--gamma", type=float, default=0.99)
    parser.add_argument("--out", type=Path, default=Path("experiments/results/safety.json"))
    args = parser.parse_args()
    rng = np.random.default_rng(0)
    rows = []
    for k in range(args.mdps):
        mdp, pi, mu, depth = random_mdp(rng)
        S, A = pi.shape
        spec = EnvSpec(A, (S,), S, args.gamma)
        wins = windows(mdp, mu, depth)
        q_pi = q_values(mdp, args.gamma, pi)
        row = {"mdp": k}
        for label, factory in (("budget", make_operator), ("q_lambda(1)", make_reference("q_lambda", 1.0)),
                               ("retrace(1)", make_reference("retrace", 1.0))):
            op = factory(spec)
            fp = float(np.abs(apply(op, wins, q_pi, pi, mu, args.gamma, S, A) - q_pi).max())
            ratios = []
            for d in [rng.normal(size=(S, A)) for _ in range(5)] + [np.sign(pi - mu + 1e-12)]:
                q1 = rng.normal(size=(S, A))
                r1 = apply(op, wins, q1, pi, mu, args.gamma, S, A)
                r2 = apply(op, wins, q1 + d, pi, mu, args.gamma, S, A)
                ratios.append(float(np.abs(r1 - r2).max() / np.abs(d).max()))
            row[label] = {"fixed_point_error": fp, "max_ratio": max(ratios)}
        rows.append(row)
        print(row, flush=True)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(rows, indent=1))


if __name__ == "__main__":
    main()
