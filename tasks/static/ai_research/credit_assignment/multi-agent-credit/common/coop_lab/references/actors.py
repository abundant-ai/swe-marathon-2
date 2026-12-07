"""Decentralized softmax actors for the policy-gradient references."""

from __future__ import annotations

import numpy as np


def softmax(logits: np.ndarray) -> np.ndarray:
    """Softmax over the last axis."""
    z = logits - logits.max(-1, keepdims=True)
    e = np.exp(z)
    return e / e.sum(-1, keepdims=True)


class SoftmaxActor:
    """π_i(· | o_i) = softmax(ψ_i θ_i), with separate parameters per agent.

    ``update`` takes an off-policy, credit-weighted likelihood-ratio step:
    θ_i += β Σ_t w_{t,i} c_{t,i} ψ_{t,i} ⊗ (e_{a_{t,i}} − π_i(· | o_{t,i})) / max(1, Σ_t ψ_{t,i}²),
    where w is agent i's own importance ratio π_i/μ_i, clipped at ``clip``,
    and c the credit chosen by the learner.
    """

    def __init__(self, num_agents: int, num_actions: int, obs_dim: int, beta: float, clip: float = 5.0) -> None:
        """Start from the uniform policy."""
        self.theta = np.zeros((num_agents, obs_dim, num_actions))
        self.beta, self.clip = beta, clip

    def probs(self, psi: np.ndarray) -> np.ndarray:
        """``(..., N, A)`` action distributions for observation features ``(..., N, d_o)``."""
        return softmax(np.einsum("...id,ida->...ia", psi, self.theta))

    def update(self, psi: np.ndarray, actions: np.ndarray, behavior: np.ndarray, credit: np.ndarray) -> None:
        """One step from a batch: ``psi (n, N, d_o)``, ``actions (n, N)``, ``behavior (n, N, A)``, ``credit (n, N)``."""
        pi = self.probs(psi)
        taken = np.take_along_axis(pi, actions[..., None], -1)[..., 0]
        mu = np.take_along_axis(behavior, actions[..., None], -1)[..., 0]
        weight = np.minimum(taken / np.maximum(mu, 1e-12), self.clip) * credit
        glp = -pi
        np.put_along_axis(glp, actions[..., None], np.take_along_axis(glp, actions[..., None], -1) + 1.0, -1)
        grad = np.einsum("nid,nia->ida", psi * weight[..., None], glp)
        norm = (psi ** 2).sum(0)[..., None]
        self.theta += self.beta * grad / np.maximum(norm, 1.0)
