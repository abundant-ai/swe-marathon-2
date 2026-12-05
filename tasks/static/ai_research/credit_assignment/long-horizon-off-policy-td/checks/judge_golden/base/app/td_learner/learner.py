"""Bookkeeping: running averages over episodes and the eta_n = eta_0 / sqrt(n) schedule."""
import numpy as np

from .rule import episode_statistics, solve

LAM, ETA0 = 0.9, 1e-3


class Learner:
    def __init__(self, spec, mode):
        d = spec.feature_dim
        self.A, self.b, self.C = np.zeros((d, d)), np.zeros(d), np.zeros((d, d))
        self.n, self.mode, self.theta = 0, mode, np.zeros(d)

    def update(self, episodes):
        for ep in episodes:
            phi, phi_bar, pi_taken = dense_features(ep, self.theta, self.mode, len(self.b))
            A, b, C = episode_statistics(phi, phi_bar, pi_taken, ep.rewards, ep.discounts, LAM)
            self.n += 1
            self.A += (A - self.A) / self.n
            self.b += (b - self.b) / self.n
            self.C += (C - self.C) / self.n
        self.theta = solve(self.A, self.b, self.C, ETA0 / np.sqrt(self.n))

    def q_values(self, feature_index, feature_value):
        return np.einsum("...k,...k->...", self.theta[feature_index], feature_value)


def dense_features(ep, theta, mode, d):
    """phi_t for taken actions, expected next features under the target, and pi(a_t|x_t)."""
    T = ep.length
    full = np.zeros((T + 1, ep.feature_index.shape[1], d))
    np.add.at(full, (np.arange(T + 1)[:, None, None], np.arange(full.shape[1])[None, :, None], ep.feature_index),
              ep.feature_value)
    target = ep.target_probs if mode == "evaluation" else greedy(full @ theta)
    phi = full[np.arange(T), ep.actions]
    phi_bar_next = np.einsum("ta,tad->td", target[1:], full[1:])
    return phi, phi_bar_next, target[np.arange(T), ep.actions]


def greedy(q):
    return (q == q.max(-1, keepdims=True)) / (q == q.max(-1, keepdims=True)).sum(-1, keepdims=True)


def make_learner(spec, mode):
    return Learner(spec, mode)
