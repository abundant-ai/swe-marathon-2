"""One configurable learner behind every reference in ``coop_lab.references``.

A reference is a critic, a multi-step correction for its targets, an
optional reward model, and an optional actor:

1. Rewards: the delivered rewards, or a return decomposition that fits a
   per-step reward model r̂(s, a) so that each episode's discounted sum of
   r̂ matches its discounted delivered return (valid in every delivery mode).
2. Critic: trained toward multi-step targets (see :mod:`.traces`) on those
   rewards, under the target policy (evaluation) or its own policy (control).
3. Credit: the critic's exact Shapley and counterfactual credit under the
   current policy, from its coalition table. Difference rewards instead read
   credit off a model of the immediate reward.
4. Control: greedy on per-agent utilities (value-based references), or a
   softmax actor updated with the chosen credit (policy-gradient references).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from coop_lab.exact import credit_from_coalitions
from coop_lab.references import critics
from coop_lab.references.actors import SoftmaxActor
from coop_lab.references.steps import Steps, flatten
from coop_lab.references.traces import per_step_coefficients, product_corrections, rbis_corrections
from coop_lab.types import CreditDefinition, Episode, GameSpec, Mode


@dataclass(frozen=True)
class ReferenceConfig:
    """Settings of a reference learner.

    Attributes:
        critic: ``joint``, ``vdn``, ``qmix``, ``qplex``, ``pairwise``, ``additive``, or ``independent``.
        trace: Target correction, one of :data:`coop_lab.references.traces.TRACES`.
        lam: Trace parameter λ.
        alpha: Critic step size.
        actor: ``none`` (evaluation only), ``greedy`` (on utilities), or ``softmax``.
        actor_credit: Credit that drives the softmax actor: ``advantage``,
            ``counterfactual``, ``shapley``, or ``difference``.
        beta: Actor step size.
        reward: ``delivered``, ``decomposed_additive``, or ``decomposed_pairwise``.
        reward_alpha: Step size of the reward model (decomposition and difference rewards).
        reward_passes: Passes of the reward model over each batch.
        difference_readout: Read credit off the immediate-reward model (difference rewards).
    """

    critic: str
    trace: str = "td0"
    lam: float = 0.9
    alpha: float = 0.5
    actor: str = "none"
    actor_credit: str = "advantage"
    beta: float = 1.0
    reward: str = "delivered"
    reward_alpha: float = 0.5
    reward_passes: int = 3
    difference_readout: bool = False


def build_critic(kind: str, spec: GameSpec):
    """Construct a zero-initialized critic of ``kind`` for ``spec``."""
    N, A, ds, do = spec.num_agents, spec.num_actions, spec.state_dim, spec.obs_dim
    if kind == "joint":
        return critics.joint_critic(N, A, ds)
    if kind == "vdn":
        return critics.vdn_critic(N, A, do)
    if kind == "qmix":
        return critics.MonotoneMixer(N, A, ds, do)
    if kind == "qplex":
        return critics.DuplexMixer(N, A, ds, do)
    if kind == "pairwise":
        return critics.pairwise_critic(N, A, ds)
    if kind == "additive":
        return critics.additive_critic(N, A, ds)
    if kind == "independent":
        return critics.IndependentCritics(N, A, do)
    raise ValueError(f"unknown critic {kind!r}")


def episode_weights(steps: Steps) -> np.ndarray:
    """Γ_t = Π_{u<t} γ_u within each episode, ``(n,)``."""
    out = np.ones(len(steps.rewards))
    for e in range(len(steps.offsets) - 1):
        start, end = steps.offsets[e], steps.offsets[e + 1]
        out[start + 1:end] = np.cumprod(steps.discounts[start:end - 1])
    return out


class ReferenceLearner:
    """A ``TeamLearner`` assembled from a ``ReferenceConfig``."""

    def __init__(self, spec: GameSpec, mode: Mode, config: ReferenceConfig) -> None:
        """Build the critic, reward models, and actor; everything starts at zero.

        Raises:
            ValueError: The configuration cannot serve ``mode`` or ``spec``.
        """
        if mode == "control" and config.actor == "none":
            raise ValueError("this reference has no policy and supports evaluation mode only")
        self.spec, self.mode, self.config = spec, mode, config
        self.critic = build_critic(config.critic, spec)
        self.reward_model = None
        if config.reward == "decomposed_additive":
            self.reward_model = critics.additive_critic(spec.num_agents, spec.num_actions, spec.state_dim)
        elif config.reward == "decomposed_pairwise":
            self.reward_model = critics.pairwise_critic(spec.num_agents, spec.num_actions, spec.state_dim)
        self.immediate = None
        if config.difference_readout or config.actor_credit == "difference":
            self.immediate = critics.pairwise_critic(spec.num_agents, spec.num_actions, spec.state_dim)
        self.actor = SoftmaxActor(spec.num_agents, spec.num_actions, spec.obs_dim, config.beta) \
            if config.actor == "softmax" else None

    # Policies -------------------------------------------------------------------------------------

    def _own_probs(self, psi: np.ndarray) -> np.ndarray:
        """The learner's own policy at observation features ``(n, N, d_o)``, ``(n, N, A)``."""
        if self.actor is not None:
            return self.actor.probs(psi)
        n, N = psi.shape[:2]
        out = np.full((n, N, self.spec.num_actions), 1.0 / self.spec.num_actions)
        if self.config.actor == "greedy":
            for i in range(N):
                util = self.critic.utilities(i, psi[:, i])
                out[:, i] = np.eye(self.spec.num_actions)[util.argmax(-1)]
        return out

    def _policy_at(self, probs: np.ndarray | None, psi: np.ndarray) -> np.ndarray:
        return probs if self.mode == "evaluation" and probs is not None else self._own_probs(psi)

    # Learning -------------------------------------------------------------------------------------

    def _fit_decomposition(self, steps: Steps) -> np.ndarray:
        """Fit the return-decomposition model and return its per-step rewards ``(n,)``."""
        weight = episode_weights(steps)
        totals = np.add.reduceat(weight * steps.rewards, steps.offsets[:-1])
        episode = np.repeat(np.arange(len(totals)), np.diff(steps.offsets))
        # Every step of an episode shares its residual, so the step size is divided by the mean
        # episode length: one pass then moves an episode's prediction by about alpha times its residual.
        alpha = self.config.reward_alpha / max(1.0, float(np.mean(np.diff(steps.offsets))))
        for _ in range(self.config.reward_passes):
            pred = self.reward_model.q(steps.phi, steps.psi, steps.actions)
            residual = totals - np.add.reduceat(weight * pred, steps.offsets[:-1])
            self.reward_model.update(steps.phi, steps.psi, steps.actions, residual[episode], alpha, scale=weight)
        return self.reward_model.q(steps.phi, steps.psi, steps.actions)

    def _corrections(self, steps: Steps, delta: np.ndarray, pi_t: np.ndarray) -> np.ndarray:
        cfg = self.config
        pi_taken = np.take_along_axis(pi_t, steps.actions[..., None], -1)[..., 0]
        mu_taken = np.take_along_axis(steps.behavior, steps.actions[..., None], -1)[..., 0]
        if cfg.trace in ("rbis", "rbis_agent"):
            log_ratio = np.log(np.maximum(pi_taken, 1e-12)) - np.log(np.maximum(mu_taken, 1e-12))
            return rbis_corrections(delta, steps.discounts, log_ratio, cfg.lam, steps.offsets, cfg.trace == "rbis_agent")
        coeffs = per_step_coefficients(cfg.trace, cfg.lam, pi_taken, mu_taken, delta.shape[1])
        return product_corrections(delta, steps.discounts, coeffs, steps.offsets)

    def update(self, episodes: Sequence[Episode]) -> None:
        """Learn from a batch: reward model, critic, then actor."""
        steps = flatten(episodes)
        pi_t = self._policy_at(steps.target, steps.psi)
        pi_next = self._policy_at(steps.target_next, steps.psi_next)
        rewards = steps.rewards if self.reward_model is None else self._fit_decomposition(steps)
        if self.immediate is not None:
            for _ in range(self.config.reward_passes):
                err = steps.rewards - self.immediate.q(steps.phi, steps.psi, steps.actions)
                self.immediate.update(steps.phi, steps.psi, steps.actions, err, self.config.reward_alpha)
        C = self.critic.channels
        q = self.critic.q(steps.phi, steps.psi, steps.actions).reshape(-1, C)
        nxt = self.critic.expected(steps.phi_next, steps.psi_next, pi_next).reshape(-1, C)
        delta = rewards[:, None] + steps.discounts[:, None] * nxt - q
        errors = self._corrections(steps, delta, pi_t)
        self.critic.update(steps.phi, steps.psi, steps.actions, errors[:, 0] if C == 1 else errors, self.config.alpha)
        if self.actor is not None and self.mode == "control":
            credit = self._credit_rows(steps.phi, steps.psi, steps.actions, pi_t, self.config.actor_credit)
            self.actor.update(steps.psi, steps.actions, steps.behavior, credit)

    # Queries --------------------------------------------------------------------------------------

    def _credit_rows(self, phi: np.ndarray, psi: np.ndarray, actions: np.ndarray, probs: np.ndarray,
                     kind: str) -> np.ndarray:
        """``(n, N)`` credit of a kind for paired rows; ``difference`` is the aristocrat utility of r̂."""
        source = self.immediate if kind == "difference" else self.critic
        shapley, counterfactual, advantage = credit_from_coalitions(source.coalitions(phi, psi, actions, probs))
        if kind == "advantage":
            return np.repeat(advantage[:, None], self.spec.num_agents, axis=1)
        return shapley if kind == "shapley" else counterfactual

    def values(self, episode: Episode) -> np.ndarray:
        """V̂(s_t) = E_{b~π} Q̂(s_t, b) for every state, ``(T+1,)``."""
        probs = self._policy_at(episode.target_probs, episode.observations)
        v = self.critic.expected(episode.states, episode.observations, probs)
        return v.reshape(len(episode.states), -1).mean(1)

    def credit(self, episode: Episode, definition: CreditDefinition) -> np.ndarray:
        """The critic's exact credit of the given definition at every step, ``(T, N)``.

        Difference rewards read credit off the immediate-reward model instead of the critic.
        """
        T = len(episode.actions)
        probs = self._policy_at(None if episode.target_probs is None else episode.target_probs[:T],
                                episode.observations[:T])
        source = self.immediate if self.config.difference_readout else self.critic
        table = source.coalitions(episode.states[:T], episode.observations[:T], episode.actions, probs)
        shapley, counterfactual, _ = credit_from_coalitions(table)
        return shapley if definition == "shapley" else counterfactual

    def policy(self, observations: np.ndarray) -> np.ndarray:
        """Each agent's action distribution from its own observation row, ``(N, A)``."""
        return self._own_probs(observations[None])[0]
