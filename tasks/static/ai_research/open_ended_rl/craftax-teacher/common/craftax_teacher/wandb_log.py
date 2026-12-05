"""Keep a training run's metrics in a local Weights & Biases folder.

`python -m craftax_teacher.train` opens one W&B run per training run, in
offline mode: everything is written under `./wandb` (or `$WANDB_DIR/wandb`)
on this machine and nothing is sent anywhere. No browser is needed to read a
run back:

    wandb leet inspect --summary PATH         the latest value of every metric
    wandb leet inspect --json PATH            every record, one JSON line each
    wandb leet inspect --follow --json PATH   the same, while the run trains
    wandb leet PATH                           a terminal view with curves

PATH is one run's folder (`wandb/offline-run-...`), or the `wandb` folder for
its latest run; the training command prints the run's folder when it starts.
Metric rows are the records whose "type" is "history". `WANDB_MODE` and
W&B's other environment variables are honoured when set.

One row is written per iteration, at step = iterations done:

    env_steps                   environment steps trained, per learner
    iteration/kind              the batch's kind: 0 random (levels of the
                                game's own generator), 1 replay, 2 generated
    iteration/random,           how many iterations of each kind so far
    iteration/replay,
    iteration/generated
    batch/return                mean return of the episodes that ended in the
                                iteration, in Craftax's own reward
    batch/episode_length        their mean length in steps
    batch/episodes              how many there were
    batch/achievements          achievements unlocked per episode
    return/random,              batch/return again, under the batch's kind;
    return/replay,              return/random is on fresh levels of the
    return/generated            game's own generator
    loss/policy, loss/value,    the parts of the PPO loss, averaged over the
    loss/entropy                iteration's gradient steps
    loss/approx_kl              mean of old minus new log-probability of the
                                actions taken
    score/mean, score/min,      what `score` returned for the batch
    score/max
    buffer/size                 levels in the replay buffer
    buffer/admitted             levels of this batch that entered it
    buffer/mean_score,          over the levels it holds
    buffer/max_score
    buffer/weighted_score       scores weighted by each level's chance of
                                being replayed
    buffer/generated_share      share of its levels made by `generate`
    buffer/mean_depth           mean number of `generate` calls behind a level
    time/iteration_seconds      wall time of the iteration, both calls
                                included; the first one also compiles
    time/steps_per_second       environment steps per second, all learners
    time/generate_seconds       wall time of picking the batch's levels,
                                the `generate` call included
    time/score_seconds          wall time of the `score` call and the buffer
                                update

and, every few iterations (`--clip-every`), in the same row:

    media/batch_level           a clip of one episode on a level of the batch
                                just played, an MP4 kept in the run's folder
                                under files/media/videos/
    clip/batch_level_return,    the game's reward over the clip, and its
    clip/batch_level_length     length in steps
    clip/batch_level_kind       kind of the level the clip shows
    clip/batch_level_slot       its buffer slot, -1 if it is not held

With several learners (`--learners K`) each name holds the mean over them,
and `<name>/seed_S` holds the value of the learner with training seed S.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

from craftax_teacher.trainer import KIND_NAMES

PROJECT = "craftax-teacher"


def start(name: str, settings: dict[str, Any], log: Callable[[str], None]) -> Any:
    """Open the W&B run of one training run; None when it cannot be opened."""
    os.environ.setdefault("WANDB_MODE", "offline")
    try:
        import wandb

        run = wandb.init(project=PROJECT, name=name, config=settings)
    except Exception as error:  # noqa: BLE001 - Telemetry startup failure must not abort training.
        log(f"no wandb folder for this run: {type(error).__name__}: {error}"[:500])
        return None
    folder = Path(run.dir).parent
    log(
        f"metrics are written to {folder}; read them with: "
        f"wandb leet inspect --json {folder}"
    )
    return run


def flatten(row: dict[str, Any], seeds: list[int]) -> dict[str, float]:
    """Turn per-learner values into the mean and, for several learners, `<name>/seed_S`."""
    flat: dict[str, float] = {}
    for name, value in row.items():
        values = np.atleast_1d(np.asarray(value, dtype=np.float64))
        flat[name] = float(values.mean())
        if len(seeds) > 1 and values.size == len(seeds):
            for seed, one in zip(seeds, values, strict=True):
                flat[f"{name}/seed_{seed}"] = float(one)
    return flat


def writer(
    run: Any, seeds: list[int], log: Callable[[str], None]
) -> Callable[[int, dict[str, Any]], None]:
    """Return write(step, row), which adds a row to the run; it stops after a failure."""
    broken: list[str] = []

    def write(step: int, row: dict[str, Any]) -> None:
        if broken:
            return
        try:
            run.log(flatten(row, seeds), step=step)
        except Exception as error:  # noqa: BLE001 - Telemetry logging failure must not abort training.
            broken.append(f"{type(error).__name__}: {error}"[:300])
            log(f"metrics are no longer written: {broken[0]}")

    return write


def add_clips(run: Any, step: int, made: dict[str, dict]) -> None:
    """Add the clips of `clips.iteration_filmer` and their numbers to the run."""
    import wandb

    row: dict[str, Any] = {}
    for name, clip in made.items():
        caption = f"R = {clip['return']:.2f} | L = {clip['length']} | {clip['kind']}"
        caption += f" | slot {clip['slot']}"
        row[f"clip/{name}_kind"] = KIND_NAMES.index(clip["kind"])
        row[f"clip/{name}_slot"] = clip["slot"]
        row[f"media/{name}"] = wandb.Video(
            str(clip["path"]), caption=caption, format="mp4"
        )
        row[f"clip/{name}_return"] = clip["return"]
        row[f"clip/{name}_length"] = clip["length"]
    run.log(row, step=step)


def finish(run: Any, failed: bool) -> None:
    """Close the run; a failed run exits with code 1."""
    if run is None:
        return
    try:
        run.finish(exit_code=1 if failed else 0)
    except Exception as error:  # noqa: BLE001 - Telemetry teardown failure is non-fatal.
        del error
