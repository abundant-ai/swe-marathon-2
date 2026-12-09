"""Run every calibration job of the task on one machine and record the scores.

This is an authoring tool. It measures the reference points the reward is
built from, at the task's own run length:

* ``replay``: soft actor-critic (MuJoCo) or DQN (MinAtar) on the plain task,
  the kind of learner the task forbids. Its score is the ceiling.
* ``reference:<regime>``: the reference streaming learner under a randomly
  drawn presentation with that hard condition (dropouts, late rewards or a
  mid-run change). The mean over the regimes is the floor.
* ``reference_plain``: the reference on the plain task, for the record.
* ``zero`` and ``random``: a constant action and a uniformly random policy.

Each finished run is appended to ``<out>/runs.jsonl`` at once, so a run that
is cut off keeps what it measured. Jobs still unfinished at ``--hours`` are
abandoned.

Usage:
    python scripts/calibrate.py --out /app/experiments/calibration --jobs 30 --hours 5
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

os.environ.setdefault("JAX_PLATFORMS", "cpu")
os.environ.setdefault(
    "XLA_FLAGS", "--xla_cpu_multi_thread_eigen=false intra_op_parallelism_threads=1"
)
for name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(name, "1")

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

CONTINUOUS = ("HalfCheetah", "Walker2d", "Ant", "Humanoid", "Hopper")
DISCRETE = ("Breakout", "SpaceInvaders", "Asterix", "Freeway", "Seaquest")


def stream_run(job: tuple[str, str, int, int]) -> dict:
    """Run a streaming learner of one kind on a task and return the run's record."""
    import numpy as np
    import streamer as reference
    from build_baselines import random_learner, zero_learner
    from runner import presentation as presentations
    from runner.budget import param_budget
    from runner.compiled import CompiledLearner, export_learner
    from runner.loop import final_score, run_stream
    from runner.specs import RunConfig
    from runner.tasks import make_task

    kind, task_name, seed, steps = job
    task = make_task(task_name)
    if kind.startswith("reference:"):
        drawn = presentations.sample(
            task.observation_spec,
            np.random.default_rng(seed),
            action=task.action_spec,
            total_steps=steps,
            regime=kind.partition(":")[2],
        )
    else:
        drawn = presentations.identity(task.observation_spec)
    obs = drawn.spec(task.observation_spec)
    make = {"random": random_learner, "zero": zero_learner}.get(
        kind, reference.make_learner
    )
    learner = make(
        obs, task.action_spec, RunConfig(param_budget(obs, task.action_spec), steps)
    )
    compiled = CompiledLearner(export_learner(learner, obs, task.action_spec))
    start = time.perf_counter()
    log = run_stream(compiled, task, drawn, steps, seed)
    return {
        "kind": kind,
        "task": task_name,
        "seed": seed,
        "steps": steps,
        "score": final_score(log, steps),
        "failure": log.failure,
        "seconds": time.perf_counter() - start,
        "delay": drawn.delay,
        "blank": drawn.blank,
        "extra": drawn.extra,
        "change_step": drawn.change_step,
        "curve": curve(log.episodes, steps),
    }


def curve(
    episodes: list[tuple[int, float]], steps: int, bins: int = 100
) -> list[float | None]:
    """Mean return of the episodes ending in each of ``bins`` equal parts of the run."""
    sums, counts = [0.0] * bins, [0] * bins
    for end, value in episodes:
        index = min(bins - 1, (end - 1) * bins // steps)
        sums[index] += value
        counts[index] += 1
    return [total / count if count else None for total, count in zip(sums, counts)]


def replay_run(job: tuple[str, str, int, int]) -> dict:
    """Run the replay learner on a plain task and return the run's record."""
    from replay_ceiling import any_run

    _, task_name, seed, steps = job
    start = time.perf_counter()
    record = any_run((task_name, seed, steps))
    record["curve"] = curve(record.pop("episodes"), steps)
    record["seconds"] = time.perf_counter() - start
    return record


def one(job: tuple[str, str, int, int]) -> dict:
    """Dispatch one job by kind."""
    return replay_run(job) if job[0] == "replay" else stream_run(job)


def main() -> int:
    """Queue the jobs longest first and write records as they finish."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--jobs", type=int, default=os.cpu_count())
    parser.add_argument("--hours", type=float, default=5.0)
    parser.add_argument("--steps", type=int, default=200_000)
    parser.add_argument("--short-steps", type=int, default=200_000)
    parser.add_argument("--replay-seeds", type=int, default=3)
    parser.add_argument("--replay-seed-base", type=int, default=50_000)
    parser.add_argument(
        "--floor-seeds", type=int, default=4, help="reference runs per task and regime"
    )
    parser.add_argument(
        "--no-replay", action="store_true", help="skip the replay ceilings"
    )
    parser.add_argument("--tasks", nargs="+", default=list(CONTINUOUS + DISCRETE))
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + args.hours * 3600

    slow = [name for name in args.tasks if name in CONTINUOUS]
    fast = [name for name in args.tasks if name in DISCRETE]
    jobs: list[tuple[str, str, int, int]] = []
    if not args.no_replay:
        jobs += [
            ("replay", name, args.replay_seed_base + seed, args.steps)
            for seed in range(args.replay_seeds)
            for name in slow
        ]
        jobs += [
            ("replay", name, args.replay_seed_base + seed, args.steps)
            for seed in range(args.replay_seeds)
            for name in fast
        ]
    jobs += [
        (f"reference:{regime}", name, 10_000 + 100 * index + seed, args.steps)
        for seed in range(args.floor_seeds)
        for index, regime in enumerate(("dropouts", "late_rewards", "change"))
        for name in args.tasks
    ]
    jobs += [
        ("zero", name, 40_000 + seed, args.short_steps)
        for seed in range(2)
        for name in args.tasks
    ]
    jobs += [
        ("random", name, 20_000 + seed, args.short_steps)
        for seed in range(2)
        for name in args.tasks
    ]
    jobs += [
        ("reference_plain", name, 60_000 + seed, args.steps)
        for seed in range(3)
        for name in args.tasks
    ]

    done = 0
    with (
        ProcessPoolExecutor(args.jobs, max_tasks_per_child=1) as pool,
        (args.out / "runs.jsonl").open("a") as sink,
    ):
        pending = {pool.submit(one, job): job for job in jobs}
        try:
            for future in as_completed(
                pending, timeout=max(1.0, deadline - time.monotonic())
            ):
                job = pending[future]
                try:
                    record = future.result()
                except Exception as error:  # noqa: BLE001 - keep measuring the other jobs
                    record = {
                        "kind": job[0],
                        "task": job[1],
                        "seed": job[2],
                        "steps": job[3],
                        "error": repr(error)[:300],
                    }
                sink.write(json.dumps(record) + "\n")
                sink.flush()
                done += 1
                print(
                    f"[{done}/{len(jobs)}] {job[0]} {job[1]} {job[2]}: {record.get('score', record.get('error'))}",
                    flush=True,
                )
        except TimeoutError:
            print(
                f"deadline reached with {len(jobs) - done} jobs unfinished", flush=True
            )
            sink.flush()
            os._exit(0)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
