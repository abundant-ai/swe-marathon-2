"""Helpers shared by the family builders: table allocation and policy mixing."""

from __future__ import annotations

import numpy as np

from ..features import FeatureKind, random_groups, state_action_features
from ..mdp import FeatureMap, FiniteMDP


class Tables:
    """Mutable tables used while a builder lays out an MDP.

    Builders fill transitions with ``set``, then call ``freeze``. Every
    (s, a) pair defaults to a self-loop with zero reward.
    """

    def __init__(self, num_states: int, num_actions: int, branching: int = 1) -> None:
        """Allocate tables for S states, A actions, and K successors per pair."""
        S, A, K = num_states, num_actions, branching
        self.successors = np.repeat(np.arange(S)[:, None, None], A, 1).repeat(K, 2)
        self.probs = np.zeros((S, A, K))
        self.probs[..., 0] = 1.0
        self.reward_mean = np.zeros((S, A))
        self.reward_std = np.zeros((S, A))
        self.terminal = np.zeros(S, dtype=bool)
        self.start = np.zeros(S)

    def set(self, state: int | np.ndarray, action: int | np.ndarray | slice, nxt: int | np.ndarray,
            reward: float | np.ndarray = 0.0, noise: float | np.ndarray = 0.0) -> None:
        """Set a deterministic transition (or a vectorized batch of them).

        Args:
            state: State index or array of indices.
            action: Action index, array, or slice.
            nxt: Next state(s), broadcast against ``state``.
            reward: Mean reward.
            noise: Reward noise standard deviation.
        """
        self.successors[state, action, :] = np.asarray(nxt)[..., None] if np.ndim(nxt) else nxt
        self.probs[state, action, :] = 0.0
        self.probs[state, action, 0] = 1.0
        self.reward_mean[state, action] = reward
        self.reward_std[state, action] = noise

    def freeze(self) -> FiniteMDP:
        """Return the finished, validated MDP."""
        self.successors[self.terminal] = np.arange(self.terminal.shape[0])[self.terminal, None, None]
        self.probs[self.terminal] = 0.0
        self.probs[self.terminal, :, 0] = 1.0
        self.reward_mean[self.terminal] = 0.0
        self.reward_std[self.terminal] = 0.0
        mdp = FiniteMDP(self.successors.astype(np.int64), self.probs, self.reward_mean,
                        self.reward_std, self.terminal, self.start / self.start.sum())
        mdp.validate()
        return mdp


def uniform(num_states: int, num_actions: int) -> np.ndarray:
    """Uniform policy over all actions. Returns ``(S, A)``."""
    return np.full((num_states, num_actions), 1.0 / num_actions)


def distractor_explore(num_states: int, num_actions: int, distractors: np.ndarray,
                       bias: float) -> np.ndarray:
    """Exploration distribution that puts ``bias`` of its mass on distractor actions.

    Args:
        num_states: S.
        num_actions: A.
        distractors: Indices of distractor actions; may be empty.
        bias: Fraction in [0, 1] spread uniformly over distractors; the rest is
            uniform over all actions.

    Returns:
        ``(S, A)`` probabilities.
    """
    probs = uniform(num_states, num_actions) * (1.0 - bias if len(distractors) else 1.0)
    if len(distractors):
        probs[:, distractors] += bias / len(distractors)
    return probs


def make_features(kind: FeatureKind, num_actions: int, terminal: np.ndarray, coords: np.ndarray,
                  rng: np.random.Generator, alias_fraction: float,
                  alias_groups: np.ndarray | None = None, **options: int) -> FeatureMap:
    """Build a feature map for a family, generating alias groups if needed.

    Args:
        kind: Feature kind.
        num_actions: A.
        terminal: Terminal flags.
        coords: State coordinates for tile coding.
        rng: Randomness for features and aliasing.
        alias_fraction: Fraction of states to merge when ``kind == "aliased"``
            and no family-specific groups are given.
        alias_groups: Optional family-specific partition.
        **options: Passed to ``state_action_features`` (tilings, tiles_per_dim,
            random_dim).

    Returns:
        The feature map.
    """
    if kind == "aliased" and alias_groups is None:
        alias_groups = random_groups(terminal.shape[0], alias_fraction, rng)
    return state_action_features(kind, num_actions, terminal, coords, rng,
                                 alias_groups=alias_groups, **options)
