"""Reproduce any reported result with one command.

Each run is one ``python -m runner run`` invocation whose ``--out`` file is the
log recorded in ``results.json``, so a score can be recomputed from its log.
Runs are launched several at a time, one process each, so that the timing is
the same as a single run on one core.

    python experiments/run_experiment.py --learner streamer --tasks Hopper --regimes clean dropouts
    python experiments/run_experiment.py --learner baseline --conditions 7 8 9 --seeds 0 1 2
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOGS = ROOT / "experiments" / "logs"
REGIMES = ("clean", "dropouts", "late_rewards", "change")


def job_command(
    learner: str,
    task: str,
    regime: str,
    seed: int,
    condition: int,
    steps: int,
    out: Path,
) -> list[str]:
    """The runner command that produces one log."""
    command = [
        sys.executable,
        "-m",
        "runner",
        "run",
        "--learner",
        learner,
        "--tasks",
        task,
        "--seeds",
        str(seed),
        "--steps",
        str(steps),
        "--jobs",
        "1",
        "--out",
        str(out),
    ]
    if regime != "clean":
        command += ["--presentation-seed", str(condition), "--regime", regime]
    return command


def run_one(job) -> str:
    """Run one job and return a one line summary."""
    learner, task, regime, seed, condition, steps, out = job
    out.parent.mkdir(parents=True, exist_ok=True)
    environment = dict(os.environ)
    environment["PYTHONPATH"] = f"{ROOT / 'experiments'}:{ROOT}"
    result = subprocess.run(
        job_command(learner, task, regime, seed, condition, steps, out),
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )
    (out.parent / f"{out.stem}.stdout.txt").write_text(result.stdout + result.stderr)
    if out.exists():
        record = json.loads(out.read_text())[0]
        return f"{out.name}: score {record['score']} steps {record['steps']} failure {record['failure']}"
    return f"{out.name}: FAILED\n{result.stdout[-2000:]}\n{result.stderr[-2000:]}"


def main() -> int:
    """Parse arguments, build the job list and run it."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--learner", default="streamer")
    parser.add_argument(
        "--tasks", nargs="+", default=["Hopper", "Breakout", "SpaceInvaders"]
    )
    parser.add_argument("--regimes", nargs="+", default=["clean"])
    parser.add_argument("--seeds", nargs="+", type=int, default=[0])
    parser.add_argument(
        "--conditions",
        nargs="+",
        type=int,
        default=[7, 8, 9],
        help="presentation seeds used for the hard regimes",
    )
    parser.add_argument("--steps", type=int, default=200_000)
    parser.add_argument("--tag", default="run")
    parser.add_argument("--jobs", type=int, default=16)
    args = parser.parse_args()

    jobs = []
    for task in args.tasks:
        for regime in args.regimes:
            for index, seed in enumerate(args.seeds):
                condition = args.conditions[index % len(args.conditions)]
                out = (
                    LOGS
                    / f"{args.tag}_{args.learner}_{task}_{regime}_{condition}_{seed}.json"
                )
                jobs.append(
                    (args.learner, task, regime, seed, condition, args.steps, out)
                )
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        for line in pool.map(run_one, jobs):
            print(line, flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
