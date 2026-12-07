"""Multi-step off-policy corrections for a critic's targets.

With the expected TD error δ_t = r_t + γ_t E_{b~π} Q(s_{t+1}, b) − Q(s_t, a_t),
the target of step t is Q(s_t, a_t) + Σ_{k≥t} (Π_{u=t}^{k-1} γ_u) β_{t,k} δ_k.

* ``td0``: β_{t,k} = 1[k = t] (one-step expected SARSA).
* ``lambda``: β = λ^{k−t}, no correction (on-policy TD(λ)).
* ``retrace``: β = Π_{u=t+1}^{k} λ min(1, ρ_u), ρ_u the joint ratio Π_i π_i/μ_i.
* ``retrace_agent``: β = Π_u λ Π_i min(1, π_i/μ_i) (per-agent truncation).
* ``tree_backup``: β = Π_u λ π(a_u | s_u) (target probability of the joint action).
* ``rbis``: β = min(λ^{k−t}, Π_{u=t+1}^{k} ρ_u) (recency-bounded importance sampling).
* ``rbis_agent``: β = Π_i min(λ^{(k−t)/N}, Π_u ρ_{i,u}).

Errors are computed per channel: one channel for a team critic, one per
agent for independent critics, which use only their own agent's ratio.
"""

from __future__ import annotations

import numpy as np

TRACES = ("td0", "lambda", "retrace", "retrace_agent", "tree_backup", "rbis", "rbis_agent")


def per_step_coefficients(kind: str, lam: float, pi_taken: np.ndarray, mu_taken: np.ndarray,
                          channels: int) -> np.ndarray:
    """c_u for product-form traces, shape ``(n, channels)``.

    Args:
        kind: A product-form trace (not ``rbis`` or ``rbis_agent``).
        lam: λ in [0, 1].
        pi_taken: ``(n, N)`` π_i(a_i | o_i) of the taken actions.
        mu_taken: ``(n, N)`` μ_i(a_i | o_i) of the taken actions.
        channels: 1, or N for independent critics.
    """
    ratio = pi_taken / np.maximum(mu_taken, 1e-12)
    if channels > 1:
        own = {"td0": 0.0 * ratio, "lambda": lam + 0.0 * ratio, "retrace": lam * np.minimum(1.0, ratio),
               "retrace_agent": lam * np.minimum(1.0, ratio), "tree_backup": lam * pi_taken}
        return own[kind]
    if kind == "td0":
        c = np.zeros(len(ratio))
    elif kind == "lambda":
        c = np.full(len(ratio), lam)
    elif kind == "retrace":
        c = lam * np.minimum(1.0, ratio.prod(1))
    elif kind == "retrace_agent":
        c = lam * np.minimum(1.0, ratio).prod(1)
    elif kind == "tree_backup":
        c = lam * pi_taken.prod(1)
    else:
        raise ValueError(f"{kind!r} is not a product-form trace")
    return c[:, None]


def product_corrections(delta: np.ndarray, discounts: np.ndarray, coeffs: np.ndarray,
                        offsets: np.ndarray) -> np.ndarray:
    """Target minus Q for product-form traces, by backward recursion within each episode.

    ``G_t − Q_t = δ_t + γ_t c_{t+1} (G_{t+1} − Q_{t+1})``, restarting at every episode end.

    Args:
        delta: ``(n, C)`` expected TD errors.
        discounts: ``(n,)`` per-step discounts.
        coeffs: ``(n, C)`` trace coefficients c_u.
        offsets: ``(E + 1,)`` episode row offsets.
    """
    out = np.zeros_like(delta)
    for e in range(len(offsets) - 1):
        start, end = offsets[e], offsets[e + 1]
        carry = np.zeros(delta.shape[1])
        for t in range(end - 1, start - 1, -1):
            carry = delta[t] + (discounts[t] * coeffs[t + 1] * carry if t + 1 < end else 0.0)
            out[t] = carry
    return out


def rbis_corrections(delta: np.ndarray, discounts: np.ndarray, log_ratio: np.ndarray, lam: float,
                     offsets: np.ndarray, per_agent: bool, tolerance: float = 1e-4) -> np.ndarray:
    """Target minus Q for recency-bounded importance sampling, truncated where λ^h < ``tolerance``.

    Args:
        delta: ``(n, 1)`` expected TD errors (team critics only).
        discounts: ``(n,)`` per-step discounts.
        log_ratio: ``(n, N)`` log π_i(a_i)/μ_i(a_i).
        lam: λ in (0, 1).
        offsets: Episode row offsets.
        per_agent: Bound each agent's ratio product by λ^{h/N} instead of the joint product by λ^h.
        tolerance: Truncation of the window.
    """
    n, N = log_ratio.shape
    horizon = int(np.ceil(np.log(tolerance) / np.log(lam))) if 0 < lam < 1 else 64
    out = delta.copy()
    episode = np.repeat(np.arange(len(offsets) - 1), np.diff(offsets))
    cum = np.cumsum(log_ratio, axis=0)
    disc_cum = np.cumsum(np.log(np.maximum(discounts, 1e-300)))
    for h in range(1, horizon + 1):
        t = np.arange(n - h)
        k = t + h
        valid = episode[t] == episode[k]
        if not valid.any():
            break
        t, k = t[valid], k[valid]
        log_prod = cum[k] - cum[t]  # Σ_{u=t+1}^{k} log ρ_u, per agent
        if per_agent:
            beta = np.exp(np.minimum(h * np.log(lam) / N, log_prod).sum(1))
        else:
            beta = np.exp(np.minimum(h * np.log(lam), log_prod.sum(1)))
        # Π_{u=t}^{k-1} γ_u; the terminal step is always the last of its episode, so never inside.
        disc = np.exp(disc_cum[k - 1] - np.where(t > 0, disc_cum[np.maximum(t - 1, 0)], 0.0))
        out[t, 0] += disc * beta * delta[k, 0]
    return out
