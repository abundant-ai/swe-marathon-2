"""Reference target rules, as Python rules and in the expression language.

Most references are return-based operators (Munos et al., 2016) with a trace
coefficient c_t:

    G_t = r_t + g_t * (v_{t+1} + c_{t+1} * (G_{t+1} - q_{t+1})),   G at the end bootstraps on v_T.

| Name | Trace c_t | Parameters |
| --- | --- | --- |
| ``n_step`` | uncorrected n-step return bootstrapping on v | n (expression form for n <= 4) |
| ``q_lambda`` | lambda (Harutyunyan et al., 2016) | lam |
| ``tree_backup`` | lambda * pi_t (Precup et al., 2000) | lam |
| ``retrace`` | lambda * min(1, pi_t / mu_t) (Munos et al., 2016) | lam |
| ``truncated_is`` | lambda * min(clip, pi_t / mu_t) | lam, clip |
| ``vtrace`` | V-trace targets on v (Espeholt et al., 2018), used as G_t = r_t + g_t * vs_{t+1} | lam, rho_bar, c_bar |
| ``rbis`` | recency-bounded importance sampling (Daley et al., 2023); Python only | lam |

Every reference uses the weight w_t = 1. ``reference(name, **params)`` returns
the Python rule; ``symbolic_reference(name, **params)`` returns the same rule
as a ``rulelab.symbolic.Rule`` (not available for ``rbis`` or ``n_step`` with
n > 4, which need more than four carries).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

from .symbolic import Rule
from .types import StepInputs

DEFAULTS: dict[str, dict[str, float]] = {
    "n_step": {"n": 3},
    "q_lambda": {"lam": 0.8},
    "tree_backup": {"lam": 0.9},
    "retrace": {"lam": 0.9},
    "truncated_is": {"lam": 0.9, "clip": 2.0},
    "vtrace": {"lam": 0.9, "rho_bar": 1.0, "c_bar": 1.0},
    "rbis": {"lam": 0.9},
}


def _ratio(steps: StepInputs) -> np.ndarray:
    """pi / mu with the expression language's protected division."""
    safe = np.abs(steps.mu) >= 1e-9
    return np.where(safe, steps.pi / np.where(safe, steps.mu, 1.0), 0.0)


def _finish(G: np.ndarray, steps: StepInputs) -> tuple[np.ndarray, np.ndarray]:
    G = np.where(steps.mask, G, 0.0)
    return G, steps.mask.astype(np.float64)


@dataclass(frozen=True)
class TraceRule:
    """Return-based operator with a per-step trace coefficient (see module docstring).

    Attributes:
        coefficient: Maps step inputs to the ``(B, T)`` array of c_t.
        name: Label.
    """

    coefficient: Callable[[StepInputs], np.ndarray]
    name: str = ""

    def targets(self, steps: StepInputs) -> tuple[np.ndarray, np.ndarray]:
        """Return ``(G, w)`` of shape ``(B, T)``; w is 1 on real steps."""
        B, T = steps.shape
        c = self.coefficient(steps)
        G = np.zeros((B, T))
        lengths = steps.lengths
        carry = steps.v_end.copy()
        for t in range(T - 1, -1, -1):
            carry = np.where(t + 1 >= lengths, steps.v_end, carry)
            G[:, t] = steps.r[:, t] + steps.g[:, t] * carry
            carry = steps.v[:, t] + c[:, t] * (G[:, t] - steps.q[:, t])
        return _finish(G, steps)


@dataclass(frozen=True)
class NStep:
    """Uncorrected n-step return bootstrapping on v, cut at the episode end."""

    n: int

    def targets(self, steps: StepInputs) -> tuple[np.ndarray, np.ndarray]:
        """Return ``(G, w)`` of shape ``(B, T)``."""
        B, T = steps.shape
        lengths = steps.lengths
        carries = [steps.v_end.copy() for _ in range(self.n)]  # carries[k] = k-step target at t+1
        G = np.zeros((B, T))
        for t in range(T - 1, -1, -1):
            at_end = t + 1 >= lengths
            carries = [np.where(at_end, steps.v_end, c) for c in carries]
            nxt = [steps.v[:, t]] + [steps.r[:, t] + steps.g[:, t] * carries[k] for k in range(self.n - 1)]
            G[:, t] = steps.r[:, t] + steps.g[:, t] * carries[self.n - 1]
            carries = nxt
        return _finish(G, steps)


@dataclass(frozen=True)
class VTrace:
    """V-trace state-value targets vs on v, used for action values as G_t = r_t + g_t * vs_{t+1}."""

    lam: float
    rho_bar: float
    c_bar: float

    def targets(self, steps: StepInputs) -> tuple[np.ndarray, np.ndarray]:
        """Return ``(G, w)`` of shape ``(B, T)``."""
        B, T = steps.shape
        rho = _ratio(steps)
        lengths = steps.lengths
        vs = steps.v_end.copy()
        v_next = steps.v_end.copy()
        G = np.zeros((B, T))
        for t in range(T - 1, -1, -1):
            at_end = t + 1 >= lengths
            vs = np.where(at_end, steps.v_end, vs)
            v_next = np.where(at_end, steps.v_end, v_next)
            r, g, v = steps.r[:, t], steps.g[:, t], steps.v[:, t]
            G[:, t] = r + g * vs
            vs = (v + np.minimum(self.rho_bar, rho[:, t]) * (r + g * v_next - v)
                  + g * self.lam * np.minimum(self.c_bar, rho[:, t]) * (vs - v_next))
            v_next = v
        return _finish(G, steps)


@dataclass(frozen=True)
class RBIS:
    """Recency-bounded importance sampling (Daley et al., ICML 2023).

    G_t = q_t + sum_{k >= t} (prod_{i=t}^{k-1} g_i) * beta_{t,k} * delta_k with
    delta_k = r_k + g_k v_{k+1} - q_k and beta_{t,k} = min(lam^(k-t), prod_{i=t+1}^{k} rho_i).
    Terms whose coefficient falls below ``cutoff`` are dropped.
    """

    lam: float
    cutoff: float = 1e-8

    def targets(self, steps: StepInputs) -> tuple[np.ndarray, np.ndarray]:
        """Return ``(G, w)`` of shape ``(B, T)``."""
        B, T = steps.shape
        mask = steps.mask
        lengths = steps.lengths
        idx = np.arange(T)
        v_next = np.where(idx[None, :] + 1 < lengths[:, None],
                          np.concatenate([steps.v[:, 1:], np.zeros((B, 1))], axis=1),
                          steps.v_end[:, None])
        delta = np.where(mask, steps.r + steps.g * v_next - steps.q, 0.0)
        # A zero ratio or discount becomes log value -1000: exp(-1000) is exactly 0 in float64, and finite
        # logs keep differences of cumulative sums well defined.
        with np.errstate(divide="ignore"):
            log_rho = np.where(mask, np.maximum(np.log(_ratio(steps)), -1e3), 0.0)
            log_g = np.where(mask, np.maximum(np.log(steps.g), -1e3), -1e3)
        cum_rho = np.concatenate([np.zeros((B, 1)), np.cumsum(log_rho, axis=1)], axis=1)  # cum_rho[:, k+1]
        cum_g = np.concatenate([np.zeros((B, 1)), np.cumsum(log_g, axis=1)], axis=1)
        log_lam = np.log(self.lam) if self.lam > 0 else -np.inf
        horizon = T if self.lam >= 1 else min(T, int(np.ceil(np.log(self.cutoff) / log_lam)) + 1)
        G = steps.q.copy()
        for j in range(horizon):  # j = k - t
            k_slice = slice(j, T)
            t_slice = slice(0, T - j)
            log_trace = cum_rho[:, j + 1:T + 1] - cum_rho[:, 1:T - j + 1]  # sum_{i=t+1}^{k} log rho_i
            log_disc = cum_g[:, j:T] - cum_g[:, 0:T - j]  # sum_{i=t}^{k-1} log g_i
            coef = np.exp(log_disc + np.minimum(j * log_lam if j else 0.0, log_trace))
            G[:, t_slice] += coef * delta[:, k_slice]
        return _finish(G, steps)


def _coefficient(name: str, lam: float, clip: float) -> Callable[[StepInputs], np.ndarray]:
    if name == "q_lambda":
        return lambda s: np.full(s.shape, lam)
    if name == "tree_backup":
        return lambda s: lam * s.pi
    if name == "retrace":
        return lambda s: lam * np.minimum(1.0, _ratio(s))
    if name == "truncated_is":
        return lambda s: lam * np.minimum(clip, _ratio(s))
    raise KeyError(name)


def reference(name: str, **params: float) -> TraceRule | NStep | VTrace | RBIS:
    """Python reference rule ``name`` with ``params`` overriding ``DEFAULTS[name]``.

    Raises:
        KeyError: Unknown name or parameter.
    """
    settings = {**DEFAULTS[name], **params}
    if set(settings) != set(DEFAULTS[name]):
        raise KeyError(f"unknown parameters for {name}: {sorted(set(settings) - set(DEFAULTS[name]))}")
    if name == "n_step":
        return NStep(int(settings["n"]))
    if name == "vtrace":
        return VTrace(settings["lam"], settings["rho_bar"], settings["c_bar"])
    if name == "rbis":
        return RBIS(settings["lam"])
    return TraceRule(_coefficient(name, settings["lam"], settings.get("clip", np.inf)), name)


def _num(x: float) -> str:
    return repr(float(x))


def symbolic_reference(name: str, **params: float) -> Rule:
    """The same reference written in the expression language.

    Raises:
        KeyError: Unknown name or parameter.
        ValueError: The rule has no expression form (``rbis``, ``n_step`` with n > 4).
    """
    settings = {**DEFAULTS[name], **params}
    if set(settings) != set(DEFAULTS[name]):
        raise KeyError(f"unknown parameters for {name}")
    lam = _num(settings.get("lam", 0.0))
    trace = {
        "q_lambda": lam,
        "tree_backup": f"{lam} * pi",
        "retrace": f"{lam} * min(1, pi / mu)",
        "truncated_is": f"{lam} * min({_num(settings.get('clip', 0.0))}, pi / mu)",
    }
    if name in trace:
        return Rule.parse("r + g * c0", "1", ["v"], [f"v + {trace[name]} * (r + g * c0 - q)"], name=name)
    if name == "n_step":
        n = int(settings["n"])
        if not 1 <= n <= 4:
            raise ValueError("the expression form of n_step needs 1 <= n <= 4")
        update = ["v"] + [f"r + g * c{k}" for k in range(n - 1)]
        return Rule.parse(f"r + g * c{n - 1}", "1", ["v"] * n, update, name=f"n_step_{n}")
    if name == "vtrace":
        rho_bar, c_bar = _num(settings["rho_bar"]), _num(settings["c_bar"])
        update = [f"v + min({rho_bar}, pi / mu) * (r + g * c1 - v) + g * {lam} * min({c_bar}, pi / mu) * (c0 - c1)",
                  "v"]
        return Rule.parse("r + g * c0", "1", ["v", "v"], update, name="vtrace")
    raise ValueError(f"{name} has no expression form")
