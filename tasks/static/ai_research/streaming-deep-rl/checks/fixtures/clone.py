"""The reference learner unchanged. Expected: every check passes."""

from __future__ import annotations

from streamer.base import make_learner as make_base


def make_learner(obs, act, run):
    return make_base(obs, act, run)
