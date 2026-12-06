"""Reference streaming learner: stream AC(lambda) and stream Q(lambda)."""

from __future__ import annotations

from runner.specs import ActionSpec, Learner, ObservationSpec, RunConfig

from streamer.actor_critic import make_actor_critic
from streamer.q_learning import make_q_learner


def make_learner(obs: ObservationSpec, act: ActionSpec, run: RunConfig) -> Learner:
    """Build the reference learner for a task shape.

    Continuous actions use stream AC(lambda); discrete actions use stream
    Q(lambda). Both use the same hyperparameters on every task.

    Args:
        obs: Presented observation shape.
        act: Presented action space.
        run: Parameter budget and run length.

    Returns:
        The learner's ``init``, ``act`` and ``update`` functions.
    """
    if act.kind == "continuous":
        return make_actor_critic(obs, act, run)
    return make_q_learner(obs, act, run)
