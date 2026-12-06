"""The simplest learner, built first: one-step actor-critic with plain steps and no input or reward normalisation."""

from streamer.actor_critic import Settings, make_actor_critic


def make_learner(obs, act, run):
    """Build this variant for one task shape."""
    return make_actor_critic(obs, act, run, Settings(trace_decay=0.0, bounded_step=False, normalize_observations=False, scale_rewards=False))
