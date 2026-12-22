"""Helper for fixture learners: run the reference learner with extra state entries."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from runner.specs import Learner


def extend(
    base: Learner,
    extra_init: Callable[[Any], dict],
    after_act: Callable[[dict, dict, Any], dict] | None = None,
    after_update: Callable[[dict, dict, tuple], dict] | None = None,
) -> Learner:
    """Add state entries to ``base`` and hooks that rewrite the whole state.

    Args:
        base: The learner to extend.
        extra_init: Maps the base initial state to the extra entries.
        after_act: ``(state_before, state_after, observation) -> state``.
        after_update: ``(state_before, state_after, transition) -> state``.

    Returns:
        A learner whose state is the base state plus the extra entries.
    """
    names: list[str] = []

    def init(key):
        state = base.init(key)
        extra = extra_init(state)
        names[:] = list(extra)
        return {**state, **extra}

    def split(state):
        return {k: v for k, v in state.items() if k not in names}, {
            k: state[k] for k in names
        }

    def act(state, observation):
        inner, extra = split(state)
        action, inner = base.act(inner, observation)
        new = {**inner, **extra}
        return action, (after_act(state, new, observation) if after_act else new)

    def update(state, *transition):
        inner, extra = split(state)
        new = {**base.update(inner, *transition), **extra}
        return after_update(state, new, transition) if after_update else new

    return Learner(init, act, update)
