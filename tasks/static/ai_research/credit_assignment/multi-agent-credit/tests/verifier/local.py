"""An in-process stand-in for ``RemoteLearner``, for calibrating trusted reference learners.

Never used on submitted code: it has no isolation. ``scripts/calibrate_references.py`` and the
author checks use it to run ``coop_lab`` references through the same measurement code.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import AbstractContextManager, contextmanager
from typing import Any

import numpy as np

from coop_lab.types import Episode, GameSpec


class LocalLearner:
    """Calls a learner object directly, with the ``RemoteLearner`` method names."""

    def __init__(self, factory: Callable[[GameSpec, str], Any]) -> None:
        """Wrap ``factory(spec, mode)``."""
        self.factory = factory
        self.learner: Any = None
        self.spec: GameSpec | None = None
        self.last_seconds = 0.0
        self.peak = 0

    def init(self, spec: GameSpec, mode: str, seconds: float) -> None:  # noqa: ARG002
        """Create the learner."""
        self.spec = spec
        self.learner = self.factory(spec, mode)

    def update(self, episodes: Sequence[Episode], seconds: float) -> float:  # noqa: ARG002
        """Update and return the CPU seconds it took."""
        start = time.process_time()
        self.learner.update(list(episodes))
        self.last_seconds = time.process_time() - start
        return self.last_seconds

    def query(self, episodes: Sequence[Episode], what: Sequence[str], seconds: float) -> dict[str, np.ndarray]:  # noqa: ARG002
        """Values and credit, concatenated over episodes."""
        start = time.process_time()
        out = {}
        for key in what:
            parts = [np.asarray(self.learner.values(ep) if key == "values" else self.learner.credit(ep, key),
                                dtype=np.float64).reshape(ep.length + (key == "values"), -1) for ep in episodes]
            out[key] = np.concatenate(parts)
            if key == "values":
                out[key] = out[key].reshape(-1)
        self.last_seconds = time.process_time() - start
        return out

    def policy(self, observations: np.ndarray, seconds: float) -> np.ndarray:  # noqa: ARG002
        """Policy on each slice."""
        return np.stack([np.asarray(self.learner.policy(o), dtype=np.float64) for o in observations])

    def snapshot(self, seconds: float) -> str | None:  # noqa: ARG002
        """Not tracked."""
        return None


def local_opener(factory: Callable[[GameSpec, str], Any]) -> Callable[[], AbstractContextManager[LocalLearner]]:
    """An opener for ``verifier.runs`` that builds ``LocalLearner(factory)``."""
    @contextmanager
    def open_learner() -> Iterator[LocalLearner]:
        yield LocalLearner(factory)
    return open_learner
