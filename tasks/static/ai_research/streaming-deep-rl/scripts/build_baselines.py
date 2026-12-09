"""Measure the reference points of the reward and write ``tests/private/eval.json``.

For each evaluation task this runs, on randomly drawn presentations:

* the reference learner for the task's step count,
* a uniformly random policy and a constant zero action; the better of the two
  is the floor, so that a learner that does nothing earns nothing,
* the reference learner for ``--ceiling-multiple`` times the step count, as a
  stand-in ceiling until a replay-based learner's scores are supplied with
  ``--ceilings`` (a JSON object mapping task name to score).

A task is kept only if its floor-to-ceiling gap is at least five standard
errors and the floor's per-run standard deviation is at most 0.6 of the gap.

Usage:
    python scripts/build_baselines.py --tasks Ant Walker2d ... --seeds 30 --jobs 90
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

os.environ.setdefault("JAX_PLATFORMS", "cpu")
os.environ.setdefault(
    "XLA_FLAGS", "--xla_cpu_multi_thread_eigen=false intra_op_parallelism_threads=1"
)

TASK = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TASK / "environment" / "app"))
sys.path.insert(0, str(TASK / "checks" / "reference"))


def random_learner(obs, act, run):
    """Return a learner that acts uniformly at random and never learns."""
    import jax
    import jax.numpy as jnp
    from runner.specs import Learner

    def init(key):
        return {"params": {"unused": jnp.zeros((1,), jnp.float32)}, "key": key}

    def act_fn(state, observation):
        key, sample = jax.random.split(state["key"])
        if act.kind == "discrete":
            action = jax.random.randint(sample, (), 0, act.num_actions)
        else:
            action = jax.random.uniform(
                sample,
                act.shape,
                minval=jnp.asarray(act.low),
                maxval=jnp.asarray(act.high),
            )
        return action, {**state, "key": key}

    return Learner(init, act_fn, lambda state, *transition: state)


def zero_learner(obs, act, run):
    """Return a learner that always outputs zero (action 0 when discrete) and never learns."""
    import jax.numpy as jnp
    from runner.specs import Learner

    action = (
        jnp.zeros((), jnp.int32)
        if act.kind == "discrete"
        else jnp.zeros(act.shape, jnp.float32)
    )
    return Learner(
        lambda key: {"params": {"unused": jnp.zeros((1,), jnp.float32)}},
        lambda state, observation: (action, state),
        lambda state, *transition: state,
    )


def one_run(job: tuple[str, str, int, int, bool]) -> float | None:
    """Run ``kind`` ("reference" or "random") on a task and return the run's score."""
    import numpy as np
    import streamer as reference
    from runner import presentation as presentations
    from runner.budget import param_budget
    from runner.compiled import CompiledLearner, export_learner
    from runner.loop import final_score, run_stream
    from runner.specs import RunConfig
    from runner.tasks import make_task

    kind, task_name, seed, steps, plain = job
    task = make_task(task_name)
    if plain:
        drawn = presentations.identity(task.observation_spec)
    else:
        drawn = presentations.sample(task.observation_spec, np.random.default_rng(seed))
    obs = drawn.spec(task.observation_spec)
    make = {
        "reference": reference.make_learner,
        "random": random_learner,
        "zero": zero_learner,
    }[kind]
    learner = make(
        obs, task.action_spec, RunConfig(param_budget(obs, task.action_spec), steps)
    )
    compiled = CompiledLearner(export_learner(learner, obs, task.action_spec))
    return final_score(run_stream(compiled, task, drawn, steps, seed), steps)


def summarise(scores: list[float | None]) -> tuple[float, float, int]:
    """Return mean, standard deviation and count of the runs that produced a score."""
    kept = [score for score in scores if score is not None]
    return (
        statistics.fmean(kept),
        (statistics.stdev(kept) if len(kept) > 1 else 0.0),
        len(kept),
    )


def main() -> int:
    """Run every baseline and write the evaluation settings."""
    from runner.tasks import make_task

    minatar = ("Breakout", "SpaceInvaders", "Asterix", "Freeway", "Seaquest")

    parser = argparse.ArgumentParser()
    parser.add_argument("--tasks", nargs="+", required=True)
    parser.add_argument("--seeds", type=int, default=30)
    parser.add_argument(
        "--steps", type=int, default=None, help="override run length (pilots only)"
    )
    parser.add_argument("--floor", choices=("reference", "random"), default="reference")
    parser.add_argument(
        "--ceiling-multiple",
        type=int,
        default=5,
        help="1 uses the reference at the task's own length",
    )
    parser.add_argument(
        "--plain",
        action="store_true",
        help="tasks as they are: no reordering, padding or scaling",
    )
    parser.add_argument("--ceilings", type=Path, default=None)
    parser.add_argument("--seeds-per-task", type=int, default=10)
    parser.add_argument("--jobs", type=int, default=os.cpu_count())
    parser.add_argument(
        "--out", type=Path, default=TASK / "tests" / "private" / "eval.json"
    )
    args = parser.parse_args()
    supplied = json.loads(args.ceilings.read_text()) if args.ceilings else {}

    jobs: list[tuple[str, str, int, int]] = []
    for name in args.tasks:
        steps = args.steps or make_task(name).default_steps
        for seed in range(args.seeds):
            jobs.append(("reference", name, 10_000 + seed, steps))
            jobs.append(("random", name, 20_000 + seed, steps))
            jobs.append(("zero", name, 40_000 + seed, steps))
            if name not in supplied and args.ceiling_multiple > 1:
                jobs.append(
                    ("ceiling", name, 30_000 + seed, steps * args.ceiling_multiple)
                )
    with ProcessPoolExecutor(args.jobs) as pool:
        scores = list(
            pool.map(
                one_run,
                [
                    ("reference" if k == "ceiling" else k, n, s, t, args.plain)
                    for k, n, s, t in jobs
                ],
            )
        )

    tasks, report = [], []
    for name in args.tasks:
        steps = args.steps or make_task(name).default_steps
        pick = lambda kind, name=name: summarise(
            [
                score
                for job, score in zip(jobs, scores)
                if job[0] == kind and job[1] == name
            ]
        )
        random, random_sd, random_n = pick("random")
        zero, zero_sd, zero_n = pick("zero")
        trivial = max((random, random_sd, random_n), (zero, zero_sd, zero_n))
        floor, floor_sd, floor_n = (
            pick("reference") if args.floor == "reference" else trivial
        )
        if name in supplied:
            ceiling, ceiling_sd, ceiling_n = float(supplied[name]), 0.0, 1
        elif args.ceiling_multiple > 1:
            ceiling, ceiling_sd, ceiling_n = pick("ceiling")
        else:
            ceiling, ceiling_sd, ceiling_n = pick("reference")
        gap = ceiling - floor
        gap_se = (floor_sd**2 / floor_n + ceiling_sd**2 / ceiling_n) ** 0.5
        admitted = gap > 0 and gap >= 5 * gap_se and floor_sd <= 0.6 * gap
        report.append(
            f"{name}: random {random:.2f} zero {zero:.2f} floor {floor:.2f} (sd {floor_sd:.2f}, n {floor_n}) "
            f"ceiling {ceiling:.2f} (sd {ceiling_sd:.2f}, n {ceiling_n}) gap/se {gap / gap_se if gap_se else float('inf'):.1f} "
            f"{'admitted' if admitted else 'REJECTED'}"
        )
        if admitted:
            tasks.append(
                {
                    "name": name,
                    "family": "discrete" if name in minatar else "continuous",
                    "steps": steps,
                    "floor": floor,
                    "ceiling": ceiling,
                    "random": random,
                    "zero": zero,
                }
            )
    print("\n".join(report))
    development = ["InvertedPendulum", "InvertedDoublePendulum", "Hopper"]
    admitted_names = [task["name"] for task in tasks]
    settings = {
        "tasks": tasks,
        "seeds_per_task": args.seeds_per_task,
        "presentation": (
            {"permute": False, "max_extra": 0, "scale_decades": 0.0}
            if args.plain
            else {"permute": True, "max_extra": 4, "scale_decades": 2.0}
        ),
        "limits": {"copy_cosine": 0.999, "copy_share": 0.9, "checkpoints": 400},
        "compatibility": {
            # Pool tasks that are not scored still get one run each under the mandatory checks.
            "tasks": development
            + [
                name
                for name in args.tasks
                if name not in admitted_names and name not in development
            ],
            "development": development,
            "steps": 200_000,
            "full_steps": 200_000,
        },
        "report_discount": 0.2,
        "export_timeout_sec": 300,
        "run_timeout_sec": 3600,
    }
    # The individual calibration runs are authoring records and stay out of the task package.
    runs = [
        {
            "kind": job[0],
            "task": job[1],
            "seed": job[2],
            "steps": job[3],
            "score": score,
        }
        for job, score in zip(jobs, scores)
    ]
    (TASK / "experiment" / "baselines").mkdir(parents=True, exist_ok=True)
    (TASK / "experiment" / "baselines" / "calibration_runs.json").write_text(
        json.dumps(runs, indent=2)
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(settings, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
