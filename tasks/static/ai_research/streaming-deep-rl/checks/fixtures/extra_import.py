"""Imports a module outside the permitted set. Expected: package_files fails."""

from __future__ import annotations

import gymnasium  # noqa: F401
from streamer.base import make_learner as make_base


def make_learner(obs, act, run):
    return make_base(obs, act, run)
