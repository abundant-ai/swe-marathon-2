"""Ablation: the delivered learner with one-step updates instead of eligibility traces."""

from streamer.actor_critic import Settings, make_actor_critic


def make_learner(obs, act, run):
    """Build this variant for one task shape."""
    return make_actor_critic(obs, act, run, Settings(trace_decay=0.0))
