"""Regenerate a named measurement with its original stream and learner settings."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from run import INITIAL_DEFAULTS

RANDOM_REPLAY = INITIAL_DEFAULTS | {
    "warm_classes": 0,
    "multiscale": True,
    "fast": True,
    "replay_ratio": 2,
}
WARM_REPLAY = RANDOM_REPLAY | {
    "warm_classes": 2,
    "burn_examples": 4800,
    "contrast": 0.65,
    "replay_old_rate": 0.2,
    "balance": 0.0,
    "energy_generator": False,
}
INITIAL_RUNS = {
    "base-fast",
    "contrast-fast",
    "contrast-full",
    "contrast-softrows",
    "contrast-warm2",
    "random-fast",
    "readout-fast",
    "replay-fast",
    "replay-warm",
    "replay-warm-realmass",
}
RANDOM_REPLAY_RUNS = {
    "burn-no-replay",
    "feature-flow",
    "replay-balance",
    "replay-energy",
    "replay-full",
    "replay-longwarm",
    "replay-lowmass",
    "replay-margin",
    "replay-pyramid",
    "replay-residual",
    "replay-warm-full",
    "replay-warm-seed42",
}
WARM_REPLAY_RUNS = {
    "energy-full",
    "energy-balanced-full",
    "energy-balanced-seed42",
    "energy-softreadout",
}


def main() -> None:
    """Rerun the measurement stored in a result file and write it elsewhere."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("measurement", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.resolve() == args.measurement.resolve():
        parser.error("Choose an output other than the original measurement.")
    result = json.loads(args.measurement.read_text())
    name = args.measurement.stem
    if name == "baseline-8":
        result = {
            "module": "plasticity_retention_learner",
            "learner_seed": 0,
            "reload": 17,
            "settings": INITIAL_DEFAULTS,
            "stream": {"n_tasks": 8, "examples_per_task": 49920, "seed": 21},
        }
    stream = result["stream"]
    runner = Path(__file__).with_name("run.py")
    command = [
        sys.executable,
        str(runner),
        "--module",
        result["module"],
        "--output",
        str(args.output),
        "--tasks",
        str(stream["n_tasks"]),
        "--examples",
        str(stream["examples_per_task"]),
        "--stream-seed",
        str(stream["seed"]),
        "--learner-seed",
        str(result["learner_seed"]),
        "--reload",
        str(result["reload"]),
    ]
    if result["module"] == "plasticity_retention_learner":
        defaults = {"energy_generator": False, "balance": 0.0}
        if name in INITIAL_RUNS:
            defaults.update(INITIAL_DEFAULTS)
        elif name in RANDOM_REPLAY_RUNS:
            defaults.update(RANDOM_REPLAY)
        elif name in WARM_REPLAY_RUNS:
            defaults.update(WARM_REPLAY)
        elif name.startswith("selected-"):
            defaults.update(WARM_REPLAY | {"energy_generator": True, "balance": 0.32})
        command += ["--settings", json.dumps(defaults | result["settings"])]
    subprocess.run(command, check=True)


if __name__ == "__main__":
    main()
