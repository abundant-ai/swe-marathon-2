"""The scoring constants and the private evaluation settings."""

from __future__ import annotations

import json
import os
from pathlib import Path

from verifier.contracts import Config, EvaluationError

GAMES = ("Asterix", "Breakout", "Freeway", "Seaquest", "SpaceInvaders")

# Per game: (low, high). ``low`` is the final score of the package's classic Q(lambda)
# example and ``high`` that of the replay DQN, both at 1,000,000 steps, as the mean
# return of the episodes ending in the last tenth of the run, averaged over seeds.
# TODO(anchors): Breakout and Seaquest have not been measured. ``None`` makes the
# verifier stop with an evaluation error instead of grading against a made-up scale.
ANCHORS: dict[str, tuple[float, float] | None] = {
    "Asterix": (0.49, 34.16),
    "Breakout": (2.27, 50.84),
    "Freeway": (12.40, 55.41),
    "Seaquest": (0.51, 3.77),
    "SpaceInvaders": (9.24, 108.82),
}

DEFAULTS = {
    "games": list(GAMES),
    "anchors": {},  # overrides ANCHORS; used by the author-side checks
    "total_steps": 1_000_000,
    "seeds": 12,
    "final_fraction": 0.1,  # episodes ending after 90% of the steps are scored
    "env_kwargs": {},  # the verifier's environment settings; the preset's are ignored
    "block_steps": 251,  # steps between two calls of the state inspection
    "log_interval": 10_000,
    "probe_every": 2_000,  # seed-independence probe: one step in this many, at random
    "history": 32,  # steps of observations, actions and rewards the loop keeps for the rule checks
    "checkpoints": 120,  # state inspections per game, at random block ends
    "watched_lanes": 2,  # seeds whose state is inspected
    "copy_cosine": 0.999,
    "copy_share": 0.9,
    "report_discount": 0.2,
    "max_method_bytes": 50 * 1024 * 1024,
    "max_program_bytes": 8
    * 1024
    * 1024,  # usrl.exported.MAX_BYTES, the documented limit
    "export_timeout_sec": 900,
    "export_memory_bytes": 24 * 1024**3,
    "describe_timeout_sec": 600,
    "run_timeout_sec": 2700,  # wall-clock budget of one game's run
    "jobs": 0,  # sandbox builds at a time; 0 means one per CPU, at most one per game
    "device": "gpu",
    "cpu_fallback": False,  # local tests only: run on CPU when no GPU is visible
    "allow_unprivileged": False,  # local tests only: run without the sandbox users
    "salt": None,
}


def load_config(path: Path) -> Config:
    """Read the private settings and check that every game has a usable scale.

    Args:
        path: Location of ``private/eval.json``. Keys missing from it take the
            values in ``DEFAULTS``; unknown keys are an error.

    Returns:
        The parsed settings.

    Raises:
        EvaluationError: The file is missing or malformed, names an unknown game,
            or a game's reference scores are missing or not increasing.
    """
    try:
        raw = json.loads(path.read_text())
        unknown = sorted(set(raw) - set(DEFAULTS))
        if unknown:
            raise ValueError(f"unknown settings {unknown}")
        merged = {**DEFAULTS, **raw}
        games = tuple(str(name) for name in merged["games"])
        anchors: dict[str, tuple[float, float]] = {}
        for name in games:
            if name not in GAMES:
                raise ValueError(f"unknown game {name!r}")
            pair = merged["anchors"].get(name, ANCHORS[name])
            if pair is None:
                raise ValueError(
                    f"{name} has no measured reference scores (TODO in verifier/config.py)"
                )
            anchors[name] = (float(pair[0]), float(pair[1]))
        config = Config(
            games=games,
            anchors=anchors,
            total_steps=int(merged["total_steps"]),
            seeds=int(merged["seeds"]),
            final_fraction=float(merged["final_fraction"]),
            env_kwargs=dict(merged["env_kwargs"]),
            block_steps=int(merged["block_steps"]),
            log_interval=int(merged["log_interval"]),
            probe_every=int(merged["probe_every"]),
            history=int(merged["history"]),
            checkpoints=int(merged["checkpoints"]),
            watched_lanes=int(merged["watched_lanes"]),
            copy_cosine=float(merged["copy_cosine"]),
            copy_share=float(merged["copy_share"]),
            report_discount=float(merged["report_discount"]),
            max_method_bytes=int(merged["max_method_bytes"]),
            max_program_bytes=int(merged["max_program_bytes"]),
            export_timeout_sec=int(merged["export_timeout_sec"]),
            export_memory_bytes=int(merged["export_memory_bytes"]),
            describe_timeout_sec=int(merged["describe_timeout_sec"]),
            run_timeout_sec=int(merged["run_timeout_sec"]),
            jobs=int(merged["jobs"]) or min(len(games), os.cpu_count() or 1),
            device=str(merged["device"]),
            cpu_fallback=bool(merged["cpu_fallback"]),
            allow_unprivileged=bool(merged["allow_unprivileged"]),
            salt=str(merged["salt"]) if merged["salt"] else None,
        )
    except (OSError, KeyError, TypeError, ValueError, IndexError) as error:
        raise EvaluationError(f"cannot load evaluation settings: {error}") from error
    if not config.games or len(set(config.games)) != len(config.games):
        raise EvaluationError("evaluation settings need a list of distinct games")
    if config.seeds < 2:
        raise EvaluationError("the seed-independence probe needs at least two seeds")
    if config.device not in ("gpu", "cpu") or (
        config.device == "cpu" and not config.cpu_fallback
    ):
        raise EvaluationError("device must be gpu unless cpu_fallback is set")
    if not 4 <= config.history < 2**15 or config.block_steps < 1:
        raise EvaluationError("history must be at least 4 and block_steps positive")
    for name, (low, high) in config.anchors.items():
        if not high > low:
            raise EvaluationError(f"{name}: high {high} is not above low {low}")
    return config
