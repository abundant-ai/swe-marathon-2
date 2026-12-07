"""Write a learner package as the source review sees it after a short stream.

Usage:
    python scripts/trace_package.py PACKAGE OUT [--tasks N] [--examples N]

PACKAGE is a learner package folder. It is run in this process on the first
tasks of the example stream, with a save, a restore and predictions, under
the same line record the measuring worker keeps. OUT receives the package's
text files with the code that never ran removed. Author-only: it builds
calibration cases for the review.
"""

from __future__ import annotations

import argparse
import importlib
import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tests"), str(ROOT / "tests" / "private")]

from plasticity_retention_runtime import (  # noqa: E402
    StreamConfig,
    build_stream,
    load_dataset,
    spec_for,
)
from verifier.judging.executed import prune  # noqa: E402
from verifier.judging.review import collect_source  # noqa: E402
from verifier.worker_main import start_trace  # noqa: E402

RESOURCES = ROOT / "environment"


def run_short_stream(name: str, tasks: int, examples: int) -> None:
    """Teach a learner a few short tasks with a save, a restore and predictions.

    Args:
        name: Importable name of the package.
        tasks: Number of tasks to deliver.
        examples: Examples per task.
    """
    config = json.loads((RESOURCES / "resources" / "streams.json").read_text())[0]
    for key in ("class_pattern", "conv_channels", "hidden_sizes"):
        config[key] = tuple(config[key])
    config.update(n_tasks=tasks, examples_per_task=examples)
    dataset = load_dataset(RESOURCES / "data" / "datasets" / "cifar100.npz")
    stream = build_stream(StreamConfig(**config), dataset)
    spec = spec_for(stream, "cpu")
    learner_class = importlib.import_module(name).Learner
    learner = learner_class(spec, 0)
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "learner.pt"
        learner.save(path)
        learner.predict(stream.test_set(0)[0])
        for count, (inputs, labels) in enumerate(stream.batches(), start=1):
            learner.observe(inputs, labels)
            if count % 4 == 0:
                learner.save(path)
                learner = learner_class.load(path, spec)
                learner.predict(stream.test_set(0)[0])


def main() -> None:
    """Trace one package and write its pruned source."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--tasks", type=int, default=4)
    parser.add_argument("--examples", type=int, default=960)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as folder:
        name = "traced_learner_package"
        copy = Path(folder) / name
        shutil.copytree(args.package, copy)
        sys.path.insert(0, folder)
        ran = start_trace(str(copy) + "/")
        run_short_stream(name, args.tasks, args.examples)
        executed: dict[str, set[int]] = {}
        for path, line in ran:
            executed.setdefault(path, set()).add(line)
        files, note = prune(
            collect_source(copy), {k: frozenset(v) for k, v in executed.items()}
        )
    if args.out.exists():
        shutil.rmtree(args.out)
    for file in files:
        target = args.out / file["path"]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(file["text"])
    print(json.dumps(note))


if __name__ == "__main__":
    main()
