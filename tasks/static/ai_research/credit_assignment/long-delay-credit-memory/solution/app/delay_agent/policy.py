"""The trained policy: event memory plus a lookup of the solved model."""

from __future__ import annotations

import numpy as np

from delay_agent.memory import EventTrie, Tracker
from delay_agent.planner import Model, continue_run
from delay_agent.tokens import SymbolTable


class EventPolicy:
    """Greedy policy of a solved model, run without learning.

    At an ordinary step (same symbol as before) whose state the model has never
    seen, or whose previous action it has no data for, the policy repeats the
    previous action, as the training runs did. Unknown states report values of 0.

    Args:
        symbols: Observation-to-symbol table (not grown at run time).
        trie: Memory trie (not grown at run time).
        model: Solved model.
        num_actions: Number of actions.
        max_events: Events recorded per episode.
    """

    def __init__(self, symbols: SymbolTable, trie: EventTrie, model: Model, num_actions: int,
                 max_events: int) -> None:
        self.symbols, self.trie, self.model = symbols, trie, model
        self.num_actions, self.max_events = num_actions, max_events
        q = model.q.astype(np.float64)
        low = np.where(np.isnan(q), np.inf, q).min(axis=1, keepdims=True) if len(q) else np.zeros((0, 1))
        low = np.where(np.isfinite(low), low, 0.0)
        self.values = np.where(np.isnan(q), low, q).astype(np.float32)
        self.tracker: Tracker | None = None

    def reset(self, num_envs: int) -> None:
        """Start new episodes in ``num_envs`` copies."""
        self.tracker = Tracker(num_envs, self.trie, self.max_events, grow=False)

    def step(self, observations: np.ndarray, prev_actions: np.ndarray,
             prev_rewards: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Actions ``(N,)`` int64 and action values ``(N, A)`` float32."""
        n = len(observations)
        if self.tracker is None or len(self.tracker.node) != n:
            self.reset(n)
        symbols = self.symbols.lookup(np.asarray(observations, np.float32), grow=False)
        keys, event = self.tracker.keys(symbols, prev_actions)
        ids = self.model.lookup(keys)
        known = ids >= 0
        default = self.model.default_action
        in_range = (symbols >= 0) & (symbols < len(default))
        actions = np.where(in_range, default[np.clip(symbols, 0, max(len(default) - 1, 0))], 0)
        actions = np.where(actions >= 0, actions, 0).astype(np.int64)
        actions[known] = self.model.greedy[ids[known]]
        prev = np.asarray(prev_actions, np.int64)
        ordinary = (~event) & (prev >= 0)
        if ordinary.any():
            idx = np.flatnonzero(ordinary)
            keep = continue_run(self.model, ids[idx], prev[idx])
            actions[idx[keep]] = prev[idx[keep]]
        values = np.zeros((n, self.num_actions), np.float32)
        values[known] = self.values[ids[known]]
        return actions, values
