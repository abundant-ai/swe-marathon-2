"""Measure the floor and ceilings of each stream. This is the first experiment.

For every stream it runs three things that do not depend on any submitted method:

- floor: the plain SGD learner, run continually over the whole stream;
- plasticity ceiling: a freshly initialised network trained on one task alone,
  for a sample of the measured tasks;
- retention ceiling: a network trained jointly on every task seen so far, at
  each retention read.

Results go to experiment/references/{development,private}.json, which
scripts/prepare.py stages into the images. Needs one GPU. Example:

    python scripts/compute_references.py development --seeds 3
    python scripts/compute_references.py private --seeds 3 --only fashion-permuted-50
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import numpy as np
import torch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "common"))
sys.path.insert(0, str(ROOT / "tests"))

from plasticity_retention_runtime import (
    Stream,
    StreamSpec,
    build_network,
    build_stream,
    default_current_tasks,
    load_dataset,
    plan_reads,
    run_stream,
    spec_for,
)
from plasticity_retention_runtime.measure import NetworkReader
from verifier.panel import stream_config, tail_tasks

LEARNING_RATES = (1e-4, 3e-4, 1e-3, 3e-3)
SGD_RATES = (0.003, 0.01, 0.03)
CEILING_TASKS = 8
JOINT_BATCH_CAP = 60_000


def load_sgd_learner() -> Any:
    """Import the plain SGD learner shipped in the development resources."""
    path = ROOT / "environment" / "resources" / "sgd_learner.py"
    spec = importlib.util.spec_from_file_location("sgd_learner", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.Learner


def train(
    spec: StreamSpec,
    stream: Stream,
    tasks: list[int],
    n_batches: int,
    learning_rate: float,
    seed: int,
) -> dict[str, torch.Tensor]:
    """Train a fresh network with Adam on examples drawn from a set of tasks.

    Args:
        spec: The stream's specification.
        stream: The stream the tasks belong to.
        tasks: Tasks to draw from. Each batch comes from one task chosen
            uniformly, so one task gives single-task training and several
            give joint training.
        n_batches: Number of gradient steps.
        learning_rate: Adam step size.
        seed: Seed for initial weights and example order.

    Returns:
        The trained parameters on the CPU.
    """
    torch.manual_seed(seed)
    rng = np.random.default_rng([seed, 8])
    network = build_network(spec)
    optimizer = torch.optim.Adam(network.parameters(), lr=learning_rate)
    for _ in range(n_batches):
        task = tasks[int(rng.integers(len(tasks)))]
        inputs, labels = stream.sample(task, stream.config.batch_size, rng)
        loss = torch.nn.functional.cross_entropy(
            network(inputs.to(spec.device)), labels.to(spec.device)
        )
        optimizer.zero_grad(set_to_none=True)
        loss.backward()
        optimizer.step()
    return {
        name: tensor.detach().cpu() for name, tensor in network.state_dict().items()
    }


def plasticity_ceiling(
    stream: Stream, spec: StreamSpec, measured: tuple[int, ...], seed: int
) -> dict[str, Any]:
    """Measure what a fresh network reaches on single tasks.

    Each sampled task gets a new network trained for as many batches as the
    task has in the stream. The learning rate with the best mean is reported.

    Args:
        stream: The stream.
        spec: Its specification.
        measured: Tasks the stream measures as the task being taught.
        seed: Seed for task sampling and training.

    Returns:
        The best mean held-out accuracy, the learning rate that gave it, and
        the mean for every learning rate tried.
    """
    rng = np.random.default_rng([seed, 9])
    sample = sorted(rng.permutation(measured)[:CEILING_TASKS].tolist())
    reader = NetworkReader(stream, spec)
    by_rate: dict[str, float] = {}
    for rate in LEARNING_RATES:
        scores = []
        for task in sample:
            length = stream.tasks[task].end_example - stream.tasks[task].first_example
            state = train(
                spec, stream, [task], length // stream.config.batch_size, rate, seed
            )
            scores.append(reader.accuracy(state, task))
        by_rate[str(rate)] = float(np.mean(scores))
    best = max(by_rate, key=by_rate.get)
    return {
        "accuracy": by_rate[best],
        "learning_rate": float(best),
        "by_learning_rate": by_rate,
    }


def retention_ceiling(
    stream: Stream, spec: StreamSpec, plan: Any, seed: int
) -> dict[str, Any]:
    """Measure what joint training keeps of earlier tasks at each retention read.

    At each read a new network is trained on every task that has ended by
    then, for as many batches as the stream has delivered (capped), and is
    measured on the same earlier tasks the stream measures there.

    Args:
        stream: The stream.
        spec: Its specification.
        plan: The stream's read plan.
        seed: Seed for training.

    Returns:
        The best mean over reads, the learning rate that gave it, and the
        mean for every learning rate tried.
    """
    reader = NetworkReader(stream, spec)
    by_rate: dict[str, float] = {}
    for rate in LEARNING_RATES:
        scores = []
        for point, earlier in sorted(plan.earlier.items()):
            seen = [
                task.index
                for task in stream.tasks
                if stream.batches_until_task_ends(task.index) <= point
            ]
            state = train(spec, stream, seen, min(point, JOINT_BATCH_CAP), rate, seed)
            scores.append(
                float(np.mean([reader.accuracy(state, task) for task in earlier]))
            )
        by_rate[str(rate)] = float(np.mean(scores))
    best = max(by_rate, key=by_rate.get)
    return {
        "accuracy": by_rate[best],
        "learning_rate": float(best),
        "by_learning_rate": by_rate,
    }


def adam_variant(base: Any) -> Any:
    """Return the plain learner with Adam in place of SGD.

    Used only to study which baseline loses plasticity. The optimizer's
    statistics are not saved, which is acceptable for an uninterrupted run.

    Args:
        base: The plain SGD learner class.

    Returns:
        A learner class with the same interface.
    """

    class AdamLearner(base):
        def __init__(self, spec: StreamSpec, seed: int, learning_rate: float) -> None:
            super().__init__(spec, seed, learning_rate=learning_rate)
            self.optimizer = torch.optim.Adam(
                self.network.parameters(), lr=learning_rate
            )

    return AdamLearner


def floor(
    stream: Stream,
    device: str,
    measured: tuple[int, ...],
    seed: int,
    rates: tuple[float, ...] = SGD_RATES,
    optimizer: str = "sgd",
) -> dict[str, Any]:
    """Measure the plain SGD learner run continually over the stream.

    The step size with the best plasticity is reported, so the floor is not
    weakened by a poor setting.

    Args:
        stream: The stream.
        device: Torch device string.
        measured: Tasks measured as the task being taught.
        seed: Seed for the learner.
        rates: Step sizes to try.
        optimizer: "sgd" for the plain learner, "adam" for its Adam variant.

    Returns:
        Mean accuracy on the measured tasks, mean accuracy on earlier tasks
        over the retention reads (None when the stream has none), observe
        time, the step size used, and the accuracy on every measured task
        for every step size tried.
    """
    learner_class = load_sgd_learner()
    if optimizer == "adam":
        learner_class = adam_variant(learner_class)
    best: dict[str, Any] | None = None
    by_rate: dict[str, dict[str, float]] = {}
    for rate in rates:
        with tempfile.TemporaryDirectory() as work_dir:
            result = run_stream(
                lambda spec, s, rate=rate: learner_class(spec, s, learning_rate=rate),
                learner_class.load,
                stream,
                Path(work_dir),
                device=device,
                seed=seed,
                current_tasks=measured,
            )
        earlier = [score for _, score in result.earlier_task_accuracy]
        entry = {
            "plasticity": float(np.mean(list(result.current_task_accuracy.values()))),
            "retention": float(np.mean(earlier)) if earlier else None,
            "observe_seconds": result.observe_seconds,
            "learning_rate": rate,
        }
        by_rate[str(rate)] = {
            str(task): score
            for task, score in sorted(result.current_task_accuracy.items())
        }
        if best is None or entry["plasticity"] > best["plasticity"]:
            best = entry
    return {**best, "task_accuracy_by_learning_rate": by_rate}


def measure_stream(
    entry: dict,
    datasets: Path,
    device: str,
    seeds: int,
    joint: bool = True,
    rates: tuple[float, ...] = SGD_RATES,
    optimizer: str = "sgd",
) -> dict[str, Any]:
    """Compute the floor and ceilings of one stream over several seeds.

    Args:
        entry: A panel entry with "config" and, for private streams,
            "tail_fraction". Development entries measure tasks spread over
            the whole stream.
        datasets: Folder holding the stream's dataset archive.
        device: Torch device string.
        seeds: Number of seeds to average.
        joint: Whether to train the retention ceiling. Without it the
            retention anchors are left empty, tasks spread over the whole
            stream are measured, and the result is for studying plasticity only.
        rates: Step sizes tried for the continually trained learner.
        optimizer: Its optimizer, "sgd" or "adam".

    Returns:
        The four anchors as means over seeds, their standard deviations, and
        the per-seed details.
    """
    config = stream_config(entry["config"])
    stream = build_stream(config, load_dataset(datasets / f"{config.dataset}.npz"))
    spec = spec_for(stream, device)
    measured = (
        tail_tasks(config.n_tasks, entry["tail_fraction"])
        if "tail_fraction" in entry and joint
        else default_current_tasks(config.n_tasks)
    )
    plan = plan_reads(stream, measured)
    with_retention = stream.compatible and joint
    runs = []
    for seed in range(seeds):
        started = time.perf_counter()
        run = {
            "floor": floor(stream, device, measured, seed, rates, optimizer),
            "plasticity_ceiling": plasticity_ceiling(stream, spec, measured, seed),
            "retention_ceiling": (
                retention_ceiling(stream, spec, plan, seed) if with_retention else None
            ),
        }
        run["seconds"] = time.perf_counter() - started
        runs.append(run)
        print(f"  {config.name} seed {seed}: {run['seconds']:.0f}s", flush=True)

    def summary(values: list[float]) -> tuple[float, float]:
        return float(np.mean(values)), float(np.std(values))

    plasticity_floor = summary([r["floor"]["plasticity"] for r in runs])
    plasticity_top = summary([r["plasticity_ceiling"]["accuracy"] for r in runs])
    reference: dict[str, Any] = {
        "plasticity_floor": plasticity_floor[0],
        "plasticity_ceiling": plasticity_top[0],
        "retention_floor": None,
        "retention_ceiling": None,
    }
    spread = {
        "plasticity_floor": plasticity_floor[1],
        "plasticity_ceiling": plasticity_top[1],
    }
    if with_retention:
        retention_floor = summary([r["floor"]["retention"] for r in runs])
        retention_top = summary([r["retention_ceiling"]["accuracy"] for r in runs])
        reference.update(
            retention_floor=retention_floor[0], retention_ceiling=retention_top[0]
        )
        spread.update(
            retention_floor=retention_floor[1], retention_ceiling=retention_top[1]
        )
    return {"reference": reference, "std": spread, "runs": runs}


def main() -> int:
    """Measure the chosen panel and write its references and details."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("panel", choices=("development", "private"))
    parser.add_argument("--seeds", type=int, default=3)
    parser.add_argument(
        "--only", nargs="*", help="Stream names to measure; default all."
    )
    parser.add_argument(
        "--device", default="cuda" if torch.cuda.is_available() else "cpu"
    )
    parser.add_argument(
        "--max-tasks",
        type=int,
        default=None,
        help="Shorten every stream to at most this many tasks.",
    )
    parser.add_argument(
        "--examples-per-task",
        type=int,
        default=None,
        help="Replace every stream's task length; longer means more passes.",
    )
    parser.add_argument("--optimizer", choices=("sgd", "adam"), default="sgd")
    parser.add_argument(
        "--rates",
        type=float,
        nargs="*",
        default=list(SGD_RATES),
        help="Step sizes of the continually trained learner.",
    )
    parser.add_argument(
        "--plasticity-only",
        action="store_true",
        help="Skip the retention ceiling, which dominates the cost.",
    )
    args = parser.parse_args()

    if args.panel == "development":
        entries = [
            {"config": c}
            for c in json.loads(
                (ROOT / "environment/resources/streams.json").read_text()
            )
        ]
        datasets = ROOT / "environment" / "data" / "datasets"
    else:
        entries = json.loads((ROOT / "scripts" / "panel.json").read_text())["streams"]
        datasets = ROOT / "tests" / "private" / "datasets"
    out = ROOT / "experiment" / "references"
    out.mkdir(parents=True, exist_ok=True)
    suffix = "-plasticity" if args.plasticity_only else ""
    target = out / f"{args.panel}{suffix}.json"
    details_path = out / f"{args.panel}{suffix}-details.json"
    references = json.loads(target.read_text()) if target.exists() else {}
    details = json.loads(details_path.read_text()) if details_path.exists() else {}
    for entry in entries:
        name = entry["config"]["name"]
        if args.only and name not in args.only:
            continue
        if args.max_tasks is not None:
            shortened = min(entry["config"]["n_tasks"], args.max_tasks)
            entry = {**entry, "config": {**entry["config"], "n_tasks": shortened}}
        if args.examples_per_task is not None:
            longer = {**entry["config"], "examples_per_task": args.examples_per_task}
            entry = {**entry, "config": longer}
        print(f"{name}", flush=True)
        measured = measure_stream(
            entry,
            datasets,
            args.device,
            args.seeds,
            joint=not args.plasticity_only,
            rates=tuple(args.rates),
            optimizer=args.optimizer,
        )
        references[name] = measured["reference"]
        details[name] = measured
        target.write_text(json.dumps(references, indent=2))
        details_path.write_text(json.dumps(details, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
