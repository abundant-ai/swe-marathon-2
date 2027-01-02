"""Run a hyperparameter sweep without touching the delivered package.

Each configuration is a copy of ``streamer`` in a scratch directory whose
package name encodes the overrides, with ``config.py`` patched textually.  The
delivered ``/app/streamer`` keeps its single frozen configuration throughout.

    python experiments/sweep.py --configs LAMBDA_VALUE=0.95 LAMBDA_VALUE=0.98 \
        --tasks Hopper --seeds 0 1 --steps 200000
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "streamer"
SCRATCH = Path("/tmp/streamer-sweeps")
LOGS = ROOT / "experiments" / "logs"


def parse_config(text: str) -> dict:
    """Turn ``"A=1,B=2"`` into ``{"A": "1", "B": "2"}``."""
    overrides = {}
    for item in [part for part in text.split(",") if part]:
        key, value = item.split("=", 1)
        overrides[key] = value
    return overrides


def remember(directory: Path, name: str, label: str) -> None:
    """Record which printed configuration a scratch package stands for."""
    index = directory / "index.json"
    table = json.loads(index.read_text()) if index.exists() else {}
    table[name] = label or "default"
    index.write_text(json.dumps(table, indent=1))


def patch(directory: Path, name: str, overrides: dict) -> None:
    """Copy the package to ``directory/<name>`` and apply constant overrides."""
    target = directory / name
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True)
    for item in SOURCE.glob("*.py"):
        shutil.copy(item, target / item.name)
    config = target / "config.py"
    text = config.read_text()
    for key, value in overrides.items():
        pattern = re.compile(rf"^{re.escape(key)} = .*$", re.MULTILINE)
        if not pattern.search(text):
            raise KeyError(f"{key} is not a constant of config.py")
        text = pattern.sub(f"{key} = {value}", text)
    config.write_text(text)


def build_name(overrides: dict) -> str:
    """A short unique package name for a set of overrides."""
    digest = hashlib.sha1(json.dumps(overrides, sort_keys=True).encode()).hexdigest()[
        :10
    ]
    return f"sweep_{digest}"


def command(learner, task, regime, seed, condition, steps, out):
    """One runner invocation."""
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
    """Parse the sweep, run every job and print the resulting scores."""
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--configs",
        nargs="+",
        default=[""],
        help="comma separated CONSTANT=value groups",
    )
    parser.add_argument("--tasks", nargs="+", default=["Hopper"])
    parser.add_argument("--regimes", nargs="+", default=["clean"])
    parser.add_argument("--seeds", nargs="+", type=int, default=[0])
    parser.add_argument("--conditions", nargs="+", type=int, default=[7])
    parser.add_argument("--steps", type=int, default=200_000)
    parser.add_argument("--jobs", type=int, default=16)
    parser.add_argument("--tag", default="sweep")
    parser.add_argument(
        "--learner",
        nargs="+",
        default=None,
        help="existing learner packages instead of patched copies",
    )
    args = parser.parse_args()

    SCRATCH.mkdir(parents=True, exist_ok=True)
    LOGS.mkdir(parents=True, exist_ok=True)
    configurations = []
    if args.learner:
        configurations = [
            (name, name, str(ROOT / "experiments")) for name in args.learner
        ]
    else:
        for group in args.configs:
            overrides = parse_config(group)
            name = build_name(overrides)
            patch(SCRATCH, name, overrides)
            remember(SCRATCH, name, group or "default")
            configurations.append((group or "default", name, str(SCRATCH)))

    jobs = []
    for label, learner, extra_path in configurations:
        for task in args.tasks:
            for regime in args.regimes:
                for index, seed in enumerate(args.seeds):
                    condition = args.conditions[index % len(args.conditions)]
                    digest = hashlib.sha1(label.encode()).hexdigest()[:8]
                    out = (
                        LOGS
                        / f"{args.tag}_{digest}_{task}_{regime}_{condition}_{seed}.json"
                    )
                    jobs.append(
                        (
                            label,
                            command(
                                learner, task, regime, seed, condition, args.steps, out
                            ),
                            extra_path,
                        )
                    )

    def run(job):
        label, line, extra_path = job
        environment = dict(os.environ)
        environment["PYTHONPATH"] = f"{extra_path}:{ROOT}"
        result = subprocess.run(
            line, cwd=ROOT, env=environment, capture_output=True, text=True, check=False
        )
        tail = (result.stdout + result.stderr).strip().splitlines()
        return f"{label}: {tail[-1] if tail else 'no output'}"

    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        for line in pool.map(run, jobs):
            print(line, flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
