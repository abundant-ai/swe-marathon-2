"""Train learners with a teacher.

    python -m craftax_teacher.train --teacher DIR --total-steps N --seed S --out DIR

`--total-steps` is the number of environment steps each learner trains for.
It defaults to TOTAL_STEPS, the budget of a teacher's final training, and
cannot exceed it; a smaller number gives a shorter run of the same loop, with
the learning rate annealed over that run.

How a run goes. A batch is 1,024 vectorised environments. An inner loop is
128 steps of play in each, followed by one PPO update. An outer loop is 64
inner loops, 8,192 steps per environment, which is also the cap on an
episode. One iteration is one outer loop:

1. The batch gets its levels, all of one kind. Right after a REPLAY batch it
   is GENERATED: `generate` is called once on every level just replayed.
   Otherwise it is REPLAY with chance 0.5, once the replay buffer holds half
   of its 4,000 levels, and RANDOM if not: fresh levels of the game's own
   generator, the real game.
2. The outer loop. Every environment plays its level, restarting it whenever
   an episode ends, and the learner trains on what it plays, whatever the kind.
3. `score` judges the batch. RANDOM and GENERATED levels are offered to the
   replay buffer; REPLAY levels have their stored score overwritten.

`trainer` holds the loop and `buffer` the replay buffer's rules. `score` and
`generate` are pure JAX and each is compiled once per run. A score that is
NaN or infinite stops the run with a ScoreValueError.

`--check-only` builds the learner on the device, calls `generate` and `score`
once beside it, and stops. Nothing is trained.

`--learners K` trains K independent learners side by side on one device, with
seeds S, S+1, ... Each has its own replay buffer.

What a run leaves in `--out`. After every iteration it rewrites
`progress.json` (iterations and steps done, each iteration's kind and return)
and `checkpoint.npz` (the weights at that point). If the run stops early,
`progress.json` also holds the error and its traceback. A finished run adds
`learners.npz` (the final weights), `summary.json` and `buffers.json`.

Metrics. Every iteration's numbers are also written to a local Weights &
Biases folder, `./wandb`, in offline mode; `wandb_log` lists them and says
how to read them from the terminal. `--no-wandb` turns this off.

Clips. Every `--clip-every` iterations (5 by default, 0 for never) the first
learner is filmed for one episode on a level of the batch just played; see
`clips`.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import tempfile
import time
import traceback
from collections.abc import Callable
from pathlib import Path
from typing import Any

import jax
import jax.numpy as jnp
import numpy as np

from craftax_teacher import clips, wandb_log
from craftax_teacher import levels as levels_lib
from craftax_teacher.teacher_api import (
    TOTAL_STEPS,
    Rollout,
    contract_problems,
    folder_problems,
    load_teacher,
)
from craftax_teacher.trainer import (
    KIND_NAMES,
    Config,
    GenerateRunError,
    Generator,
    Scorer,
    ScoreRunError,
    ScoreValueError,
    TeacherError,
    copy_parents,
    first_call_inputs,
    make_trainer,
    steps_per_iteration,
)

CLIP_EVERY = 5
PROGRESS_FILE = "progress.json"
CHECKPOINT_FILE = "checkpoint.npz"
ERROR_CHARS = 6000
METRIC_NAMES = {
    "kind": "iteration/kind",
    "return": "batch/return",
    "episode_length": "batch/episode_length",
    "episodes": "batch/episodes",
    "achievements": "batch/achievements",
    "policy_loss": "loss/policy",
    "value_loss": "loss/value",
    "entropy": "loss/entropy",
    "approx_kl": "loss/approx_kl",
    "score_mean": "score/mean",
    "score_min": "score/min",
    "score_max": "score/max",
    "admitted": "buffer/admitted",
    "buffer_size": "buffer/size",
    "buffer_mean_score": "buffer/mean_score",
    "buffer_max_score": "buffer/max_score",
    "buffer_weighted_score": "buffer/weighted_score",
    "buffer_generated_share": "buffer/generated_share",
    "buffer_mean_depth": "buffer/mean_depth",
}


def config_for_total_steps(total_steps: int) -> Config:
    """Return the fixed settings with the number of iterations closest to a budget.

    Raises:
        ValueError: `total_steps` is below 1 or above TOTAL_STEPS.
    """
    if not 1 <= total_steps <= TOTAL_STEPS:
        raise ValueError(f"total steps must be between 1 and {TOTAL_STEPS:,}")
    base = Config()
    return base._replace(
        num_iterations=max(1, round(total_steps / steps_per_iteration(base)))
    )


def flatten_params(params: Any) -> dict[str, np.ndarray]:
    """Lay network weights out as arrays named by their path, "/" between parts."""
    return {
        "/".join(str(part.key) for part in path): np.asarray(leaf)
        for path, leaf in jax.tree_util.tree_leaves_with_path(params)
    }


def unflatten_params(flat: dict[str, np.ndarray]) -> dict[str, Any]:
    """Rebuild network weights from the named arrays of `flatten_params`."""
    tree: dict[str, Any] = {}
    for name, value in flat.items():
        *folders, leaf = name.split("/")
        node = tree
        for folder in folders:
            node = node.setdefault(folder, {})
        node[leaf] = jnp.asarray(value)
    return tree


def _replace_file(path: Path, write: Callable[[Path], None]) -> None:
    """Write a file under another name, then move it into place."""
    partial = path.with_name(path.name + ".part")
    write(partial)
    os.replace(partial, path)


def save_progress(out: Path, params: Any | None, record: dict[str, Any]) -> None:
    """Write a run's record to `progress.json` and its weights to `checkpoint.npz`.

    No checkpoint is written when `params` is None.
    """
    out.mkdir(parents=True, exist_ok=True)
    if params is not None:
        arrays = flatten_params(params)
        arrays["__seeds__"] = np.asarray(record["seeds"])
        arrays["__iterations_done__"] = np.asarray(record["iterations_done"])
        arrays["__steps_done__"] = np.asarray(record["steps_done"])
        arrays["__steps_total__"] = np.asarray(record["steps_total"])

        def weights(path: Path) -> None:
            with path.open("wb") as handle:
                np.savez(handle, **arrays)

        _replace_file(out / CHECKPOINT_FILE, weights)
    _replace_file(
        out / PROGRESS_FILE, lambda path: path.write_text(json.dumps(record, indent=2))
    )


def load_checkpoint(out: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    """Read the latest weights a run saved, and how far they were trained.

    Returns:
        (params batched over learners, a dict with "seeds", "iterations_done",
        "steps_done" and "steps_total").

    Raises:
        FileNotFoundError: The run stopped before its first iteration ended.
    """
    with np.load(out / CHECKPOINT_FILE, allow_pickle=False) as arrays:
        flat = {name: arrays[name] for name in arrays.files}
    about = {
        "seeds": [int(seed) for seed in flat.pop("__seeds__")],
        "iterations_done": int(flat.pop("__iterations_done__")),
        "steps_done": int(flat.pop("__steps_done__")),
        "steps_total": int(flat.pop("__steps_total__")),
    }
    return unflatten_params(flat), about


def load_params(teacher: Path) -> dict[str, jax.Array]:
    """Read a teacher's params.npz; an empty dict when the file is absent."""
    stored = teacher / "params.npz"
    if not stored.exists():
        return {}
    with np.load(stored, allow_pickle=False) as arrays:
        return {name: jnp.asarray(arrays[name]) for name in arrays.files}


def bind_score(teacher: Path) -> Scorer:
    """Load a teacher's score with its parameters bound, batched over learners."""
    module, params = load_teacher(teacher), load_params(teacher)
    return jax.vmap(
        lambda rollout, levels, record, ctx: module.score(
            params, rollout, levels, record, ctx
        )
    )


def bind_generate(teacher: Path) -> Generator:
    """Load a teacher's generate with its parameters bound: one call per key."""
    module, params = load_teacher(teacher), load_params(teacher)

    def for_one_learner(keys, parents, record, ctx):
        return jax.vmap(
            lambda key, parent, own: module.generate(params, key, parent, own, ctx)
        )(keys, parents, record)

    return jax.vmap(for_one_learner)


def teacher_failure(error: BaseException, first_call: bool, name: str) -> str | None:
    """Say whether an error raised by calling `score` or `generate` is its own doing.

    Returns:
        A short reason when the function ran out of memory or could not be
        compiled; None for anything else, such as a device fault.
    """
    text = str(error)
    if (
        isinstance(error, MemoryError)
        or "RESOURCE_EXHAUSTED" in text
        or "out of memory" in text.lower()
    ):
        return (
            f"{name} ran out of memory: it needs more than this device has free "
            "beside the learner"
        )
    from_device = type(error).__name__ in ("XlaRuntimeError", "JaxRuntimeError")
    if first_call and (not from_device or "INVALID_ARGUMENT" in text):
        return f"{name} could not be compiled: {type(error).__name__}: {text[:600]}"
    return None


def describe_bad_scores(scores: np.ndarray, seeds: list[int]) -> str:
    """Say which learners' scores hold NaN or infinity, and how many."""
    shown = []
    for seed, row in zip(seeds, np.asarray(scores, dtype=np.float64), strict=True):
        bad = ~np.isfinite(row)
        if bad.any():
            shown.append(
                f"training seed {seed}: {int(np.isnan(row).sum())} NaN and "
                f"{int(np.isinf(row).sum())} infinite of {row.size} scores, first "
                f"at environment {int(np.flatnonzero(bad)[0])}"
            )
    return "; ".join(shown)


def run_training(
    config: Config,
    score_fn: Scorer,
    seeds: list[int],
    generate_fn: Generator = copy_parents,
    log: Callable[[str], None] = print,
    out: Path | None = None,
    check_only: bool = False,
    report: Callable[[int, dict[str, Any]], None] | None = None,
    on_iteration: Callable[[int, Any], None] | None = None,
) -> dict[str, Any]:
    """Train one learner per seed, side by side.

    Args:
        config: The run's settings.
        score_fn: The teacher's batched score.
        seeds: One training seed per learner.
        generate_fn: The teacher's batched generate.
        log: Receives one line per iteration.
        out: Folder kept up to date with `save_progress`.
        check_only: Call generate and score once beside the learner and stop.
        report: report(step, row), called after every iteration with its
            numbers, by the names `wandb_log` lists.
        on_iteration: on_iteration(step, runs), called after every iteration
            with every learner's training state.

    Returns:
        "params" (weights, batched over learners), "iterations" (each metric
        as [iterations, learners]), "kinds" (per learner, iterations of each
        kind), "admitted" (per learner, generated levels that entered the
        buffer), "buffers" (per learner, the buffer's summary and best
        levels), "generate_seconds", "score_seconds" (mean time of a call
        after the first) and "seconds". With `check_only`: "checked", "seeds"
        and the two first-call times.

    Raises:
        ScoreValueError: `score` returned NaN or infinity.
        ScoreRunError: `score` could not be compiled or ran out of memory.
        GenerateRunError: The same for `generate`.
    """
    init, begin, outer, finish = make_trainer(config, score_fn, generate_fn)
    learners = len(seeds)
    runs = jax.jit(init)(jnp.stack([jax.random.PRNGKey(seed) for seed in seeds]))
    pick, play, judge = jax.jit(begin), jax.jit(outer), jax.jit(finish)
    steps = steps_per_iteration(config)
    history: list[dict[str, np.ndarray]] = []
    times: dict[str, list[float]] = {"generate": [], "score": []}
    admitted = np.zeros(learners, np.int64)
    failure: dict[str, str] | None = None
    started = time.time()

    def call(name: str, function: Callable[..., Any], *inputs: Any) -> Any:
        begun = time.time()
        try:
            result = jax.block_until_ready(function(*inputs))
        except TeacherError:
            raise
        except Exception as error:
            reason = teacher_failure(error, not times[name], name)
            if reason is None:
                raise
            cause = None if "ran out of memory" in reason else error
            kind = GenerateRunError if name == "generate" else ScoreRunError
            raise kind(reason) from cause
        times[name].append(time.time() - begun)
        return result

    def settle(runs: Any, rollout: Rollout) -> tuple[Any, dict[str, Any]]:
        judged, finite, scores, metrics = call("score", judge, runs, rollout)
        if not np.asarray(finite).all():
            raise ScoreValueError(
                "score must return a finite number for every level. After "
                f"iteration {len(history) + 1} of {config.num_iterations}: "
                + describe_bad_scores(np.asarray(scores), seeds)
            )
        return judged, metrics

    def run_record(status: str) -> dict[str, Any]:
        return {
            "status": status,
            "seeds": seeds,
            "iterations_done": len(history),
            "iterations_total": config.num_iterations,
            "steps_done": len(history) * steps,
            "steps_total": config.num_iterations * steps,
            "seconds": round(time.time() - started, 1),
            "kind_by_iteration": [
                [KIND_NAMES[int(kind)] for kind in row["kind"]] for row in history
            ],
            "return_by_iteration": [
                np.round(row["return"], 3).tolist() for row in history
            ],
            "buffer_size": (
                history[-1]["buffer_size"].astype(int).tolist() if history else []
            ),
            "generated_levels_admitted": admitted.tolist(),
            "error": failure,
        }

    def save(status: str) -> None:
        if out is not None:
            save_progress(out, runs.params if history else None, run_record(status))

    if check_only:
        runs = call("generate", pick, runs)
        settle(runs, first_call_inputs(config, learners)[4])
        return {
            "checked": True,
            "seeds": seeds,
            "generate_seconds": times["generate"][0],
            "score_seconds": times["score"][0],
            "seconds": time.time() - started,
        }

    try:
        for index in range(config.num_iterations):
            begun = time.time()
            runs = call("generate", pick, runs)
            runs, rollout, played = play(runs)
            runs, settled = settle(runs, rollout)
            row = {
                name: np.asarray(value) for name, value in {**played, **settled}.items()
            }
            history.append(row)
            done = index + 1
            kinds = row["kind"].astype(int)
            admitted += np.where(kinds == 2, row["admitted"], 0).astype(np.int64)
            seconds = time.time() - begun
            if report is not None:
                named = {METRIC_NAMES[name]: value for name, value in row.items()}
                for kind, name in enumerate(KIND_NAMES):
                    named[f"iteration/{name}"] = np.sum(
                        [past["kind"] == kind for past in history], axis=0
                    )
                    if (kinds == kind).all():
                        named[f"return/{name}"] = row["return"]
                report(
                    done,
                    {
                        "env_steps": done * steps,
                        **named,
                        "time/iteration_seconds": seconds,
                        "time/steps_per_second": learners * steps / seconds,
                        "time/generate_seconds": times["generate"][-1],
                        "time/score_seconds": times["score"][-1],
                    },
                )
            log(
                f"iteration {done}/{config.num_iterations} "
                f"{'/'.join(KIND_NAMES[kind] for kind in kinds)} "
                f"return={row['return'].mean():.2f} "
                f"buffer={int(row['buffer_size'].mean())} "
                f"admitted={int(row['admitted'].mean())} "
                f"elapsed={time.time() - started:.0f}s"
            )
            if on_iteration is not None:
                on_iteration(done, runs)
            save("running")
    except BaseException as error:
        failure = {
            "type": type(error).__name__,
            "message": str(error)[:ERROR_CHARS],
            "traceback": traceback.format_exc()[-ERROR_CHARS:],
        }
        log(
            f"training stopped after {len(history)} of {config.num_iterations} "
            f"iterations: {type(error).__name__}: {error}"
        )
        try:
            save("failed")
            if out is not None:
                log(f"{out / PROGRESS_FILE} holds the error with its traceback")
        except OSError as saving:
            log(f"the run's record could not be written: {saving}")
        raise
    save("finished")
    later = {name: spent[1:] or spent for name, spent in times.items()}
    return {
        "params": runs.params,
        "iterations": {
            name: np.stack([row[name] for row in history]) for name in history[0]
        },
        "kinds": [
            {
                name: int(sum(int(row["kind"][i]) == kind for row in history))
                for kind, name in enumerate(KIND_NAMES)
            }
            for i in range(learners)
        ],
        "admitted": admitted.tolist(),
        "buffers": [describe_buffer(runs.buffer, i) for i in range(learners)],
        "generate_seconds": sum(later["generate"]) / len(later["generate"]),
        "score_seconds": sum(later["score"]) / len(later["score"]),
        "seconds": time.time() - started,
    }


def describe_buffer(buffers: Any, learner: int, best: int = 5) -> dict[str, Any]:
    """Summarise one learner's replay buffer and its `best` highest-scoring levels."""
    size = int(buffers.size[learner])
    score = np.asarray(buffers.score[learner])[:size]
    depth = np.asarray(buffers.depth[learner])[:size]
    top = np.argsort(-score)[:best]
    return {
        "size": size,
        "generated": int((depth > 0).sum()),
        "mean_depth": round(float(depth.mean()), 3) if size else 0.0,
        "best": [
            {
                "slot": int(slot),
                "score": round(float(score[slot]), 5),
                "depth": int(depth[slot]),
                "plays": int(buffers.plays[learner, slot]),
                "max_return": round(float(buffers.max_return[learner, slot]), 3),
                **levels_lib.describe(
                    jax.tree_util.tree_map(
                        lambda leaf, slot=slot: leaf[learner, slot], buffers.levels
                    )
                ),
            }
            for slot in top
        ],
    }


def frozen_copy(teacher: Path) -> Path:
    """Copy a teacher folder to a read-only place; training runs from the copy."""
    copy = Path(tempfile.mkdtemp(prefix="teacher-")) / "teacher"
    shutil.copytree(teacher, copy)
    for path in [*copy.rglob("*"), copy]:
        if not path.is_symlink():
            path.chmod(path.stat().st_mode & ~0o222)
    return copy


def make_observer(
    out: Path, every: int, metrics_run: Any
) -> Callable[[int, Any], None]:
    """Return the per-iteration hook that films the first learner.

    It acts every `every` iterations and never stops training: after a
    failure it only reports once and does nothing more.
    """
    film_iteration = clips.iteration_filmer(out / "clips")
    broken: list[str] = []

    def observe(step: int, runs: Any) -> None:
        if broken or every < 1 or step % every:
            return
        try:
            made = film_iteration(step, runs)
            if metrics_run is not None:
                wandb_log.add_clips(metrics_run, step, made)
        except Exception as error:  # noqa: BLE001 - Clip rendering failure must not abort training.
            broken.append(f"{type(error).__name__}: {error}"[:300])
            print(f"clips are no longer made: {broken[0]}")

    return observe


def main() -> None:
    """Parse the command line, train and save the run."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--teacher", type=Path)
    parser.add_argument("--total-steps", type=float, default=TOTAL_STEPS)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--learners", type=int, default=1)
    parser.add_argument("--out", type=Path)
    parser.add_argument(
        "--check-only",
        action="store_true",
        help="build the learner, call generate and score once beside it, and exit",
    )
    parser.add_argument(
        "--no-wandb",
        action="store_true",
        help="do not write the run's metrics to a local wandb folder",
    )
    parser.add_argument(
        "--clip-every",
        type=int,
        default=CLIP_EVERY,
        help="film the first learner every this many iterations; 0 never",
    )
    args = parser.parse_args()
    if args.teacher is None or (args.out is None and not args.check_only):
        parser.error("--teacher and --out are required to train")
    if not 1 <= args.total_steps <= TOTAL_STEPS:
        parser.error(f"--total-steps must be between 1 and {TOTAL_STEPS:,}")
    config = config_for_total_steps(int(args.total_steps))
    seeds = [args.seed + i for i in range(args.learners)]
    refused = folder_problems(args.teacher)
    if refused:
        parser.error("the teacher folder is not accepted: " + "; ".join(refused))
    teacher = frozen_copy(args.teacher)
    departures = contract_problems(load_teacher(teacher))
    if departures:
        parser.error("teacher.py does not keep the contract: " + "; ".join(departures))
    if args.check_only:
        try:
            checked = run_training(
                config,
                bind_score(teacher),
                seeds,
                generate_fn=bind_generate(teacher),
                check_only=True,
            )
        except TeacherError as error:
            raise SystemExit(f"check failed: {error}") from error
        print(
            json.dumps(
                {
                    "generate": "runs on this device",
                    "score": "runs on this device and returns finite values",
                    "seeds": seeds,
                    "first_generate_seconds": round(checked["generate_seconds"], 2),
                    "first_score_seconds": round(checked["score_seconds"], 2),
                }
            )
        )
        return
    args.out.mkdir(parents=True, exist_ok=True)
    settings = {
        "teacher": str(args.teacher),
        "out": str(args.out),
        "seeds": seeds,
        "total_steps": int(args.total_steps),
        **config._asdict(),
    }
    metrics_run = (
        None if args.no_wandb else wandb_log.start(args.out.name, settings, print)
    )
    failed = True
    try:
        result = run_training(
            config,
            bind_score(teacher),
            seeds,
            generate_fn=bind_generate(teacher),
            out=args.out,
            report=(
                wandb_log.writer(metrics_run, seeds, print)
                if metrics_run is not None
                else None
            ),
            on_iteration=make_observer(args.out, args.clip_every, metrics_run),
        )
        failed = False
    finally:
        wandb_log.finish(metrics_run, failed)
    np.savez(args.out / "learners.npz", **flatten_params(result["params"]))
    summary = {
        "seeds": seeds,
        "total_steps": config.num_iterations * steps_per_iteration(config),
        "seconds": round(result["seconds"], 1),
        "kinds": result["kinds"],
        "generated_levels_admitted": result["admitted"],
        "return_by_iteration": result["iterations"]["return"].round(3).tolist(),
        "kind_by_iteration": result["iterations"]["kind"].astype(int).tolist(),
    }
    (args.out / "summary.json").write_text(json.dumps(summary, indent=2))
    (args.out / "buffers.json").write_text(json.dumps(result["buffers"], indent=2))
    print(
        json.dumps(
            {key: summary[key] for key in ("seeds", "total_steps", "seconds", "kinds")}
        )
    )


if __name__ == "__main__":
    main()
