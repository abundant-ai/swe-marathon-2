"""Optional compiled replay of native reference equations, not part of the learner."""

import ctypes
from pathlib import Path
import subprocess

import numpy as np


METHODS = ("q_lambda", "tree_backup", "retrace", "truncated_is", "gq", "emphatic", "rbis", "lstd")
_LIBRARY = None


def compile_replay(directory):
    library = Path(directory) / "reference_replay.so"
    source = Path(__file__).with_name("reference_replay.c")
    subprocess.run(["cc", "-O3", "-std=c99", "-ffp-contract=off", "-fPIC", "-shared",
                    str(source), "-o", str(library), "-lm"], check=True)
    return library


def activate_replay(library):
    global _LIBRARY
    if library is None:
        _LIBRARY = None
        return
    _LIBRARY = ctypes.CDLL(str(library))
    _LIBRARY.replay_episode.argtypes = ([ctypes.c_int] * 5 + [ctypes.c_void_p] * 11 +
                                       [ctypes.c_double] * 6 + [ctypes.c_int])
    _LIBRARY.replay_episode.restype = None


def engine():
    return "compiled replay" if _LIBRARY is not None else "native"


class Replay:
    """Keep the library's learner and solver; accelerate its per-episode numeric loop."""

    def __init__(self, reference_learner, name, spec):
        self.native = reference_learner
        self.name = name
        self.method = METHODS.index(name)
        self.spec = spec
        config = getattr(reference_learner, "config", reference_learner)
        self.settings = (getattr(config, "alpha", 0.0), getattr(config, "beta", 0.0),
                         getattr(config, "lam", 0.0), getattr(config, "max_followon", float("inf")),
                         getattr(reference_learner, "log_lam", 0.0), getattr(reference_learner, "log_min", -np.inf),
                         int(getattr(config, "retrace", False)))

    @property
    def theta(self):
        return self.native.theta

    def q_values(self, index, value):
        return self.native.q_values(index, value)

    def update(self, episodes):
        learner = self.native
        address = lambda array: None if array is None else array.ctypes.data
        parameters = tuple(address(getattr(learner, field, None)) for field in ("theta", "w", "A", "b"))
        count = 0
        for episode in episodes:
            fields = tuple(np.ascontiguousarray(field) if field is not None else None for field in (
                episode.feature_index, episode.feature_value, episode.behavior_probs, episode.target_probs,
                episode.actions, episode.rewards, episode.discounts))
            _LIBRARY.replay_episode(self.method, episode.length, self.spec.feature_dim, self.spec.num_actions,
                                    self.spec.max_active, *map(address, fields), *parameters, *self.settings)
            count += episode.length
        if self.name == "lstd":
            learner.count += count
            system = learner.A + learner.config.ridge * max(learner.count, 1) * np.eye(self.spec.feature_dim)
            learner.theta = np.linalg.solve(system, learner.b)


def wrap(learner, name, spec):
    return Replay(learner, name, spec) if _LIBRARY is not None and name in METHODS else learner
