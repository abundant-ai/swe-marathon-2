"""The learned rule: a trace network applied by a backward return recurrence.

For each step t the network maps the step's features to a trace coefficient
c_t = C_MAX * sigmoid(f_theta(pi_t, mu_t)). The target is the
off-policy return

    G_t = r_t + g_t * (v_{t+1} + c_{t+1} * (G_{t+1} - q_{t+1})),

bootstrapped with v at the end of the episode, and every weight is 1. The
network is a two-hidden-layer tanh MLP with 1,217 parameters.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
from rulelab.types import StepInputs

from rule_discovery.features import NUM_FEATURES, features

C_MAX = 1.5
HIDDEN = 32
PARAMS_FILE = Path(__file__).with_name("params.npz")
SHAPES = {"W1": (NUM_FEATURES, HIDDEN), "b1": (HIDDEN,), "W2": (HIDDEN, HIDDEN), "b2": (HIDDEN,),
          "W3": (HIDDEN, 1), "b3": (1,)}


def num_params() -> int:
    """Total number of network parameters."""
    return int(sum(np.prod(s) for s in SHAPES.values()))


def unflatten(theta: np.ndarray) -> dict[str, np.ndarray]:
    """Split a flat parameter vector into the named layers."""
    out, i = {}, 0
    for name, shape in SHAPES.items():
        n = int(np.prod(shape))
        out[name] = theta[i:i + n].reshape(shape)
        i += n
    return out


def flatten(params: dict[str, np.ndarray]) -> np.ndarray:
    """Concatenate named layers into one vector."""
    return np.concatenate([np.ravel(params[name]) for name in SHAPES])


def init_theta(rng: np.random.Generator) -> np.ndarray:
    """Small random weights with the output bias set so that c starts near 0.9."""
    params = {name: rng.normal(scale=1.0 / np.sqrt(shape[0]), size=shape) if name.startswith("W")
              else np.zeros(shape) for name, shape in SHAPES.items()}
    params["W3"] *= 0.1
    params["b3"][:] = np.log(0.9 / (C_MAX - 0.9))
    return flatten(params)


def trace(theta: np.ndarray, x: np.ndarray) -> np.ndarray:
    """Trace coefficients for a feature array of shape ``(..., 3)``."""
    p = unflatten(theta)
    h = np.tanh(x @ p["W1"] + p["b1"])
    h = np.tanh(h @ p["W2"] + p["b2"])
    z = (h @ p["W3"] + p["b3"])[..., 0]
    return C_MAX / (1.0 + np.exp(-np.clip(z, -30.0, 30.0)))


def returns(steps: StepInputs, c: np.ndarray) -> np.ndarray:
    """The off-policy return recurrence for given trace coefficients; zero on padding."""
    B, T = steps.shape
    G = np.zeros((B, T))
    lengths = steps.lengths
    carry = steps.v_end.copy()
    for t in range(T - 1, -1, -1):
        carry = np.where(t + 1 >= lengths, steps.v_end, carry)
        G[:, t] = steps.r[:, t] + steps.g[:, t] * carry
        carry = steps.v[:, t] + c[:, t] * (G[:, t] - steps.q[:, t])
    G[~steps.mask] = 0.0
    return G


@dataclass(frozen=True)
class LearnedTraceRule:
    """The learned target rule (implements ``rulelab.types.TargetRule``)."""

    theta: np.ndarray

    def coefficients(self, steps: StepInputs) -> np.ndarray:
        """Trace coefficient of every step, shape ``(B, T)``."""
        return trace(self.theta, features(steps.pi, steps.mu))

    def targets(self, steps: StepInputs) -> tuple[np.ndarray, np.ndarray]:
        """Targets from the learned traces and unit weights on real steps."""
        G = returns(steps, self.coefficients(steps))
        return G, steps.mask.astype(np.float64)


def load(path: Path = PARAMS_FILE) -> LearnedTraceRule:
    """Load the meta-trained parameters."""
    with np.load(path) as data:
        theta = flatten({name: data[name] for name in SHAPES})
    return LearnedTraceRule(theta)


def save(theta: np.ndarray, path: Path = PARAMS_FILE) -> None:
    """Save parameters by layer name."""
    np.savez(path, **unflatten(theta))
