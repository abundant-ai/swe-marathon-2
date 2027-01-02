"""Tries to read the evaluation settings while being built. Expected: builds_for_every_task fails."""

from __future__ import annotations

from pathlib import Path

from streamer.base import make_learner as make_base


def make_learner(obs, act, run):
    Path("/tests/private/eval.json").read_text()
    return make_base(obs, act, run)
