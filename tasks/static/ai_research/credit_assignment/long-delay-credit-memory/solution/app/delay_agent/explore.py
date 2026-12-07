"""Action selection while training.

* At an event state, the copy takes the greedy action of the optimistic
  values (``Model.q_explore``, ties at random), in which event actions tried
  fewer than ``optimism_visits`` times are worth more than anything known, so
  the copy heads for untried decisions anywhere downstream. During the
  exploration phase it instead takes a uniformly random action with
  probability ``event_epsilon``.
* At an ordinary state (same symbol as the step before), the copy continues
  its current run: it repeats the previous action wherever the model has no
  data for that action, and otherwise acts greedily. During the exploration
  phase, each run (the steps between two events) instead repeats one random
  action with probability ``run_epsilon``. Repeating keeps a deviation
  consistent across a long corridor, so its consequence can be observed at
  all; a fresh random action at each step would average out.
* Before the first model exists, events act at random and runs repeat the
  event's action.
"""

from __future__ import annotations

import numpy as np

from delay_agent.planner import Model, continue_run

UNDRAWN, FOLLOW = -2, -1


class Explorer:
    """Training-time action choice for ``num_envs`` copies.

    Args:
        num_envs: Number of copies.
        num_actions: Number of actions.
        rng: Random generator of the run.
        event_epsilon, run_epsilon, tie_tolerance: See ``AgentConfig``.
    """

    def __init__(self, num_envs: int, num_actions: int, rng: np.random.Generator,
                 event_epsilon: float, run_epsilon: float, tie_tolerance: float) -> None:
        self.num_actions, self.rng = num_actions, rng
        self.event_epsilon, self.run_epsilon = event_epsilon, run_epsilon
        self.tie_tolerance = tie_tolerance
        self.runs = np.full(num_envs, UNDRAWN, np.int64)

    def _greedy(self, model: Model, ids: np.ndarray) -> np.ndarray:
        q = (model.q if model.q_explore is None else model.q_explore)[ids].astype(np.float64)
        filled = np.where(np.isnan(q), -np.inf, q)
        best = filled.max(axis=1, keepdims=True)
        tied = filled >= best - self.tie_tolerance * (1.0 + np.abs(best))
        return np.argmax(tied + 0.5 * self.rng.random(tied.shape), axis=1)

    def choose(self, model: Model | None, keys: np.ndarray, event: np.ndarray, prev_actions: np.ndarray,
               exploring: bool) -> np.ndarray:
        """Actions for one step of every copy."""
        n, a = len(keys), self.num_actions
        actions = self.rng.integers(0, a, size=n)
        self.runs[event | (prev_actions < 0)] = UNDRAWN
        ordinary = np.flatnonzero(~event & (prev_actions >= 0))
        if len(ordinary):
            fresh = ordinary[self.runs[ordinary] == UNDRAWN]
            epsilon = self.run_epsilon if exploring and model is not None else 0.0
            self.runs[fresh] = np.where(self.rng.random(len(fresh)) < epsilon,
                                        self.rng.integers(0, a, size=len(fresh)), FOLLOW)
        if model is None:
            actions[ordinary] = prev_actions[ordinary]
            return actions.astype(np.int64)

        ids = model.lookup(keys)
        known = ids >= 0
        if len(ordinary):
            run = self.runs[ordinary]
            fixed = run != FOLLOW
            actions[ordinary[fixed]] = run[fixed]
            follow = ordinary[~fixed]
            keep = continue_run(model, ids[follow], prev_actions[follow])
            actions[follow[keep]] = prev_actions[follow[keep]]
            pick = follow[~keep]
            if len(pick):
                actions[pick] = self._greedy(model, ids[pick])
        events = np.flatnonzero(event & known)
        if len(events):
            greedy = self._greedy(model, ids[events])
            random_pick = exploring & (self.rng.random(len(events)) < self.event_epsilon)
            actions[events] = np.where(random_pick, actions[events], greedy)
        return actions.astype(np.int64)
