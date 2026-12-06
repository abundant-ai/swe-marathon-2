"""Ablation: the delivered learner without reward scaling."""

from streamer.actor_critic import Settings, make_actor_critic


def make_learner(obs, act, run):
    """Build this variant for one task shape."""
    return make_actor_critic(obs, act, run, Settings(scale_rewards=False))
