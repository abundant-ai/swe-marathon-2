"""The model-based team learner behind ``make_learner``.

``update`` stores episodes and refits the model when the data have grown by
``REFIT_GROWTH`` since the last fit. Queries read the last fit only and never
change the learner.
"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np

from coop_lab.types import CreditDefinition, Episode, GameSpec, Mode
from team_credit.buffers import Buffer
from team_credit.control import improve, softmax
from team_credit.credit import coalition_table, credits
from team_credit.model import Model, fit_model
from team_credit.planning import Evaluation, evaluate

REFIT_GROWTH = 1.2


class ModelBasedLearner:
    """Fits an empirical model and reads values, credit, and a policy off it."""

    def __init__(self, spec: GameSpec, mode: Mode) -> None:
        """Create an empty learner for one game instance."""
        self.spec = spec
        self.mode = mode
        self.buffer = Buffer.empty(spec.num_agents, spec.num_actions, spec.state_dim, spec.obs_dim)
        self.model: Model | None = None
        self.evaluation: Evaluation | None = None
        self.state_matrix = np.zeros((0, spec.state_dim))
        self.obs_matrices = [np.zeros((0, spec.obs_dim)) for _ in range(spec.num_agents)]
        self.logits = [np.zeros((0, spec.num_actions)) for _ in range(spec.num_agents)]
        self.fitted_steps = 0

    # -- training -----------------------------------------------------------------------------------

    def update(self, episodes: Sequence[Episode]) -> None:
        """Store a batch and refit when the data have grown enough."""
        self.buffer.add(episodes)
        if self.buffer.steps >= REFIT_GROWTH * self.fitted_steps or self.model is None:
            self._refit()

    def _refit(self) -> None:
        buf, spec = self.buffer, self.spec
        X = len(buf.states)
        self.model = fit_model(buf.flat(), X, spec.num_agents, spec.num_actions, spec.gamma)
        self.state_matrix = buf.states.matrix().copy()
        self.obs_matrices = [index.matrix().copy() for index in buf.observations]
        if self.mode == "evaluation":
            self.evaluation = evaluate(self.model, buf.target_policy(), spec.num_actions)
        else:
            state_obs = np.stack(buf.state_obs)
            self.logits = improve(self.model, state_obs, [len(o) for o in buf.observations], spec.num_actions)
        self.fitted_steps = buf.steps

    # -- queries --------------------------------------------------------------------------------------

    def _states(self, episode: Episode) -> np.ndarray:
        return self.buffer.states.lookup(episode.states, self.state_matrix)

    def _probs(self, episode: Episode) -> np.ndarray:
        if episode.target_probs is not None:
            return np.asarray(episode.target_probs, dtype=np.float64)
        rows = [self.policy(episode.observations[t]) for t in range(len(episode.states))]
        return np.stack(rows)

    def _expected(self, x: int, probs: np.ndarray) -> float:
        ev, model = self.evaluation, self.model
        assert ev is not None and model is not None
        lo, hi = model.indptr[x], model.indptr[x + 1]
        out = ev.constant[x] + float((ev.additive[x] * probs).sum())
        if hi > lo:
            weight = np.ones(hi - lo)
            for i in range(probs.shape[0]):
                weight *= probs[i, model.pair_actions[lo:hi, i]]
            out += float(weight @ ev.delta[lo:hi])
        return out

    def values(self, episode: Episode) -> np.ndarray:
        """V̂ at every state of the episode, ``(T + 1,)``."""
        T1 = len(episode.states)
        if self.evaluation is None or self.model is None or self.model.num_states == 0:
            return np.zeros(T1)
        x = self._states(episode)
        probs = self._probs(episode)
        return np.array([self._expected(int(x[t]), probs[t]) for t in range(T1)])

    def credit(self, episode: Episode, definition: CreditDefinition) -> np.ndarray:
        """Shapley or counterfactual credit at every step, ``(T, N)``."""
        T, N = episode.actions.shape
        out = np.zeros((T, N))
        if self.evaluation is None or self.model is None or self.model.num_states == 0 or T == 0:
            return out
        ev, model = self.evaluation, self.model
        x = self._states(episode)
        probs = self._probs(episode)
        actions = np.asarray(episode.actions, dtype=np.int64)
        for t in range(T):
            s = int(x[t])
            lo, hi = model.indptr[s], model.indptr[s + 1]
            table = coalition_table(float(ev.constant[s]), ev.additive[s], model.pair_actions[lo:hi],
                                    ev.delta[lo:hi], actions[t], probs[t])
            shapley, counterfactual = credits(table, N)
            out[t] = shapley if definition == "shapley" else counterfactual
        return out

    def policy(self, observations: np.ndarray) -> np.ndarray:
        """Per-agent action distributions; row i reads only ``observations[i]``."""
        N, A = self.spec.num_agents, self.spec.num_actions
        out = np.full((N, A), 1.0 / A)
        for i in range(N):
            if len(self.logits[i]) == 0:
                continue
            o = self.buffer.observations[i].lookup(observations[i:i + 1], self.obs_matrices[i][:len(self.logits[i])])[0]
            if 0 <= o < len(self.logits[i]):
                out[i] = softmax(self.logits[i][o])
        return out
