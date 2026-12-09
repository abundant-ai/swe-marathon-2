"""Streaming learner: stream AC(lambda) and stream Q(lambda), holding observations through dropouts."""

from __future__ import annotations

from runner.specs import ActionSpec, Learner, ObservationSpec, RunConfig

from streamer.actor_critic import make_actor_critic
from streamer.observation_hold import hold_observations
from streamer.q_learning import make_q_learner


def make_learner(obs: ObservationSpec, act: ActionSpec, run: RunConfig) -> Learner:
    """Build the learner for a task shape.

    Continuous actions use stream AC(lambda); discrete actions use stream
    Q(lambda). Both use the same hyperparameters on every task, and both act
    on the last observation received when one is dropped out.

    Args:
        obs: Presented observation shape.
        act: Presented action space.
        run: Parameter budget and run length.

    Returns:
        The learner's ``init``, ``act`` and ``update`` functions.
    """
    base = (
        make_actor_critic(obs, act, run)
        if act.kind == "continuous"
        else make_q_learner(obs, act, run)
    )
    return hold_observations(base, obs)
