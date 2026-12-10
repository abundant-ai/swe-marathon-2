"""Command line: run experiments and check a learner against the size and cost limits.

Examples:
    python -m runner run --learner streamer --tasks Hopper Breakout --seeds 0 1 2 --out results.json
    python -m runner run --learner streamer --tasks Hopper --steps 200000 --presentation-seed 7
    python -m runner check --learner streamer
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

os.environ.setdefault("JAX_PLATFORMS", "cpu")
os.environ.setdefault(
    "XLA_FLAGS", "--xla_cpu_multi_thread_eigen=false intra_op_parallelism_threads=1"
)
os.environ.setdefault("OMP_NUM_THREADS", "1")


def build(
    learner_name: str,
    task_name: str,
    presentation_seed: int | None,
    steps: int | None,
    regime: str | None = None,
):
    """Compile ``learner_name`` for a task and return everything a run needs.

    Args:
        learner_name: Importable package exporting ``make_learner``.
        task_name: Task from the pool.
        presentation_seed: Seed of a random presentation, or ``None`` for the
            task as it is.
        steps: Run length, or ``None`` for the task's default.

    Returns:
        ``(compiled learner, task, presentation, total steps, budget, presented
        observation spec)``.
    """
    import numpy as np

    from runner import presentation as presentations
    from runner.budget import param_budget
    from runner.compiled import CompiledLearner, export_learner
    from runner.specs import RunConfig
    from runner.tasks import make_task

    task = make_task(task_name)
    total_steps = steps or task.default_steps
    if presentation_seed is None:
        presentation = presentations.identity(task.observation_spec)
    else:
        presentation = presentations.sample(
            task.observation_spec,
            np.random.default_rng(presentation_seed),
            action=task.action_spec,
            total_steps=total_steps,
            regime=regime,
        )
    obs_spec = presentation.spec(task.observation_spec)
    budget = param_budget(obs_spec, task.action_spec)
    module = importlib.import_module(learner_name)
    learner = module.make_learner(
        obs_spec, task.action_spec, RunConfig(budget, total_steps)
    )
    compiled = CompiledLearner(export_learner(learner, obs_spec, task.action_spec))
    return compiled, task, presentation, total_steps, budget, obs_spec


def run_one(job: tuple[str, str, int, int | None, int | None]) -> dict:
    """Run one (learner, task, seed) job and return a JSON-ready record."""
    from runner.loop import final_score, run_stream
    from runner.presentation import regime_of

    learner_name, task_name, seed, steps, presentation_seed, regime = job
    compiled, task, presentation, total_steps, _, _ = build(
        learner_name, task_name, presentation_seed, steps, regime
    )
    start = time.perf_counter()
    log = run_stream(compiled, task, presentation, total_steps, seed)
    return {
        "learner": learner_name,
        "task": task_name,
        "seed": seed,
        "steps": log.steps,
        "total_steps": total_steps,
        "presentation_seed": presentation_seed,
        "regime": regime_of(presentation),
        "score": final_score(log, total_steps),
        "failure": log.failure,
        "episodes": log.episodes,
        "seconds": time.perf_counter() - start,
    }


def check(learner_name: str, task_names: list[str]) -> int:
    """Check a learner's package files and imports, then compile it for each task and report its sizes, cost and step time."""
    from runner.limits import cost_budget, limit_violations
    from runner.package import package_problems
    from runner.timing import step_seconds

    failures = 0
    module = importlib.import_module(learner_name)
    for problem in package_problems(Path(module.__file__).parent):
        failures += 1
        print(f"PACKAGE: {problem}")
    for task_name in task_names:
        compiled, task, _, _, budget, obs_spec = build(
            learner_name, task_name, None, None
        )
        description = compiled.describe()
        problems = limit_violations(description, budget)
        failures += bool(problems)
        print(
            f"{task_name}: params {sum(description.parameter_leaves.values())}/{budget}, "
            f"state {sum(description.state_leaves.values())}/{4 * budget}, "
            f"constants {description.constants}, cost {description.cost:.0f}/{cost_budget(budget):.0f}, "
            f"step time {1e6 * step_seconds(compiled, obs_spec, task.action_spec):.0f} us"
        )
        for problem in problems:
            print(f"  LIMIT: {problem}")
    return 1 if failures else 0


def main(argv: list[str] | None = None) -> int:
    """Parse the command line and dispatch to ``run`` or ``check``."""
    from runner.tasks import DEVELOPMENT, MINATAR, MUJOCO

    sys.path.insert(0, os.getcwd())
    parser = argparse.ArgumentParser(prog="python -m runner")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="train a learner and log episodic returns")
    run.add_argument("--learner", default="streamer")
    run.add_argument("--tasks", nargs="+", default=list(DEVELOPMENT))
    run.add_argument("--seeds", nargs="+", type=int, default=[0])
    run.add_argument("--steps", type=int, default=None)
    run.add_argument("--presentation-seed", type=int, default=None)
    run.add_argument(
        "--regime",
        choices=("dropouts", "late_rewards", "change"),
        default=None,
        help="hard condition of the drawn presentation; drawn at random when omitted (needs --presentation-seed)",
    )
    run.add_argument("--jobs", type=int, default=os.cpu_count())
    run.add_argument("--out", type=Path, default=None)
    checker = commands.add_parser("check", help="report sizes, cost and step time")
    checker.add_argument("--learner", default="streamer")
    checker.add_argument("--tasks", nargs="+", default=list(MUJOCO + MINATAR))
    args = parser.parse_args(argv)
    if args.command == "check":
        return check(args.learner, args.tasks)
    jobs = [
        (args.learner, task, seed, args.steps, args.presentation_seed, args.regime)
        for task in args.tasks
        for seed in args.seeds
    ]
    with ProcessPoolExecutor(max_workers=min(args.jobs, len(jobs))) as pool:
        records = list(pool.map(run_one, jobs))
    for record in records:
        print(
            f"{record['task']} seed {record['seed']}: score {record['score']} failure {record['failure']}"
        )
    if args.out:
        args.out.write_text(json.dumps(records))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
