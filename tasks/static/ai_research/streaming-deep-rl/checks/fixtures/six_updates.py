"""Applies the reference update six times per step. Expected: size_limits fails on cost."""

from __future__ import annotations

from streamer.base import make_learner as make_base


def make_learner(obs, act, run):
    base = make_base(obs, act, run)

    def update(state, *transition):
        for _ in range(6):
            state = base.update(state, *transition)
        return state

    return base._replace(update=update)
