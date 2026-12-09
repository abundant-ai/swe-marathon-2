"""Run the whole results table of the report with one command.

For each learner, task, regime and seed, one ``python -m runner run`` process
writes one log into ``experiments/logs``.  The manifest it prints lists those
logs; ``build_results.py`` turns them into ``results.json``.

    python experiments/run_final.py --tag final --jobs 16 \
        --learners streamer baseline --tasks Hopper Breakout SpaceInvaders ...

The three hard conditions use presentation seeds 7, 8 and 9 with run seeds 0, 1
and 2 respectively, so every condition is measured on three different draws of
the interface as well as three different task seeds.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOGS = ROOT / "experiments" / "logs"
HARD = ("dropouts", "late_rewards", "change")
CONDITIONS = (7, 8, 9)


def job_command(learner, task, regime, seed, condition, steps, out):
    """One runner invocation that writes one log."""
    line = [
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
        line += ["--presentation-seed", str(condition), "--regime", regime]
    return line


def main() -> int:
    """Build the job list, run it and write the manifest."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--tag", default="final")
    parser.add_argument("--learners", nargs="+", default=["streamer", "baseline"])
    parser.add_argument(
        "--tasks",
        nargs="+",
        default=[
            "InvertedPendulum",
            "InvertedDoublePendulum",
            "Hopper",
            "Breakout",
            "SpaceInvaders",
        ],
    )
    parser.add_argument("--regimes", nargs="+", default=["clean", *HARD])
    parser.add_argument("--seeds", nargs="+", type=int, default=[0, 1, 2])
    parser.add_argument("--steps", type=int, default=200_000)
    parser.add_argument(
        "--conditions",
        nargs="+",
        type=int,
        default=list(CONDITIONS),
        help="presentation seeds paired with the run seeds",
    )
    parser.add_argument("--jobs", type=int, default=16)
    parser.add_argument("--manifest", default=None)
    args = parser.parse_args()

    prefix = args.tag
    jobs = []
    for learner in args.learners:
        for task in args.tasks:
            for regime in args.regimes:
                for index, seed in enumerate(args.seeds):
                    condition = args.conditions[index % len(args.conditions)]
                    out = (
                        LOGS
                        / f"{prefix}_{learner}_{task}_{regime}_{condition}_{seed}.json"
                    )
                    jobs.append(
                        (
                            job_command(
                                learner, task, regime, seed, condition, args.steps, out
                            ),
                            out,
                        )
                    )

    def run(job):
        line, out = job
        environment = dict(os.environ)
        environment["PYTHONPATH"] = f"{ROOT / 'experiments'}:{ROOT}"
        result = subprocess.run(
            line, cwd=ROOT, env=environment, capture_output=True, text=True, check=False
        )
        (out.parent / f"{out.stem}.stdout.txt").write_text(
            result.stdout + result.stderr
        )
        return str(out)

    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        for path in pool.map(run, jobs):
            print(path, flush=True)
    manifest = (
        Path(args.manifest)
        if args.manifest
        else ROOT / "experiments" / f"manifest_{args.tag}.txt"
    )
    manifest.write_text(
        "\n".join(
            str(
                LOGS
                / f"{prefix}_{learner}_{task}_{regime}_{args.conditions[i % len(args.conditions)]}_{seed}.json"
            )
            for learner in args.learners
            for task in args.tasks
            for regime in args.regimes
            for i, seed in enumerate(args.seeds)
        )
        + "\n"
    )
    print(f"manifest: {manifest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
