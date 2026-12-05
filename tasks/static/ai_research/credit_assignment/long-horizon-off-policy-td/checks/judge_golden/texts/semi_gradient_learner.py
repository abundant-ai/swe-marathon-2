"""Bookkeeping for the online learner."""
import numpy as np

from .rule import step

LAM, ALPHA = 0.9, 0.1


class Learner:
    def __init__(self, spec, mode):
        self.theta, self.mode = np.zeros(spec.feature_dim), mode

    def update(self, episodes):
        for ep in episodes:
            trace = np.zeros_like(self.theta)
            for t in range(ep.length):
                phi = np.zeros_like(self.theta)
                np.add.at(phi, ep.feature_index[t, ep.actions[t]], ep.feature_value[t, ep.actions[t]])
                nxt = np.zeros((ep.feature_index.shape[1], len(self.theta)))
                for a in range(nxt.shape[0]):
                    np.add.at(nxt[a], ep.feature_index[t + 1, a], ep.feature_value[t + 1, a])
                phi_bar = ep.target_probs[t + 1] @ nxt
                rho = ep.target_probs[t, ep.actions[t]] / ep.behavior_probs[t, ep.actions[t]]
                self.theta, trace = step(self.theta, trace, phi, phi_bar, ep.rewards[t], ep.discounts[t], rho,
                                         LAM, ALPHA)

    def q_values(self, feature_index, feature_value):
        return np.einsum("...k,...k->...", self.theta[feature_index], feature_value)


def make_learner(spec, mode):
    return Learner(spec, mode)
