"""Measure the floor and ceilings of each stream. This is the first experiment.

For every stream it runs three things that do not depend on any submitted method:

- floor: the supplied Adam learner, run continually over the whole stream;
- plasticity ceiling: the same learner with its network and optimizer
  initialised afresh at the start of every task, so each task is met by a
  network that has lost nothing;
- retention ceiling: a network trained jointly on every task seen so far, at
  each retention read.

Plasticity is the accuracy on each task's examples as they arrive, as in
Kumar, Marklund and Van Roy (arXiv 2308.11958). Results go to
experiment/references/{development,private}.json, which scripts/prepare.py
stages into the images. Needs one GPU. Example:

    python scripts/compute_references.py development --seeds 3
    python scripts/compute_references.py private --seeds 3 --only fashion-permuted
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
    load_dataset,
    plan_reads,
    run_stream,
    spec_for,
)
from verifier.panel import stream_config

# Adam step sizes of the published baselines; the better one is the floor.
ADAM_RATES = (1e-4, 1e-3)
JOINT_RATES = (3e-4, 1e-3)
JOINT_BATCH_CAP = 30_000


@torch.no_grad()
def held_out_accuracy(
    spec: Any, stream: Any, state: dict[str, torch.Tensor], task: int
) -> float:
    """Return the held-out accuracy of the starter network with given weights.

    Args:
        spec: The stream's specification.
        stream: The stream whose held-out set is classified.
        state: A state_dict of the starter network.
        task: Index of the task.

    Returns:
        The fraction of the task's held-out examples classified correctly.
    """
    network = build_network(spec)
    network.load_state_dict(state)
    network.eval()
    inputs, labels = stream.test_set(task)
    predicted = torch.cat(
        [
            network(inputs[start : start + 512].to(spec.device)).argmax(1).cpu()
            for start in range(0, len(labels), 512)
        ]
    )
    return float((predicted == labels).float().mean())


def load_adam_learner() -> Any:
    """Import the plain Adam learner shipped in the development resources."""
    path = ROOT / "environment" / "resources" / "adam_learner.py"
    spec = importlib.util.spec_from_file_location("adam_learner", path)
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
    by_rate: dict[str, float] = {}
    for rate in JOINT_RATES:
        scores = []
        for point, earlier in sorted(plan.earlier.items()):
            seen = [
                task.index
                for task in stream.tasks
                if stream.batches_until_task_ends(task.index) <= point
            ]
            state = train(spec, stream, seen, min(point, JOINT_BATCH_CAP), rate, seed)
            scores.append(
                float(
                    np.mean(
                        [
                            held_out_accuracy(spec, stream, state, task)
                            for task in earlier
                        ]
                    )
                )
            )
        by_rate[str(rate)] = float(np.mean(scores))
    best = max(by_rate, key=by_rate.get)
    return {
        "accuracy": by_rate[best],
        "learning_rate": float(best),
        "by_learning_rate": by_rate,
    }


def resetting(base: Any, stream: Stream) -> Any:
    """Return the plain learner made to start afresh at every task.

    The returned class knows where the stream's tasks begin, which no
    submitted learner is told. It is run without restarts.

    Args:
        base: The plain Adam learner class.
        stream: The stream whose task starts trigger a fresh network.

    Returns:
        A learner class with the same interface.
    """
    starts = {task.first_example // stream.config.batch_size for task in stream.tasks}

    class ResettingLearner(base):
        def __init__(self, spec: StreamSpec, seed: int, learning_rate: float) -> None:
            super().__init__(spec, seed, learning_rate=learning_rate)
            self.seen = 0

        def observe(self, inputs: torch.Tensor, labels: torch.Tensor) -> None:
            if self.seen and self.seen in starts:
                fresh = base(self.spec, self.seen, learning_rate=self.learning_rate)
                self.network, self.optimizer = fresh.network, fresh.optimizer
            self.seen += 1
            super().observe(inputs, labels)

    return ResettingLearner


def continual_run(
    learner_class: Any,
    stream: Stream,
    device: str,
    seed: int,
    rates: tuple[float, ...],
) -> dict[str, Any]:
    """Run a learner class over the stream once per step size.

    The step size with the best plasticity is reported, so no anchor is
    weakened by a poor setting.

    Args:
        learner_class: The plain learner or its resetting variant.
        stream: The stream.
        device: Torch device string.
        seed: Seed for the learner.
        rates: Step sizes to try.

    Returns:
        Mean accuracy on the incoming examples of the measured tasks, mean
        accuracy on earlier tasks over the retention reads (None when the
        stream has none), observe time, the step size used, and the accuracy
        on every measured task for every step size tried.
    """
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
    rates: tuple[float, ...] = ADAM_RATES,
) -> dict[str, Any]:
    """Compute the floor and ceilings of one stream over several seeds.

    Args:
        entry: A panel entry with "config".
        datasets: Folder holding the stream's dataset archive.
        device: Torch device string.
        seeds: Number of seeds to average.
        joint: Whether to train the retention ceiling. Without it the
            retention anchors are left empty and the result is for studying
            plasticity only.
        rates: Step sizes tried for the continually trained learners.

    Returns:
        The four anchors as means over seeds, their standard deviations, and
        the per-seed details.
    """
    config = stream_config(entry["config"])
    stream = build_stream(config, load_dataset(datasets / f"{config.dataset}.npz"))
    spec = spec_for(stream, device)
    plan = plan_reads(stream, stream.measured_tasks)
    with_retention = stream.compatible and joint
    plain = load_adam_learner()
    runs = []
    for seed in range(seeds):
        started = time.perf_counter()
        run = {
            "floor": continual_run(plain, stream, device, seed, rates),
            "plasticity_ceiling": continual_run(
                resetting(plain, stream), stream, device, seed, rates
            ),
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
    plasticity_top = summary([r["plasticity_ceiling"]["plasticity"] for r in runs])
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
    parser.add_argument(
        "--rates",
        type=float,
        nargs="*",
        default=list(ADAM_RATES),
        help="Adam step sizes of the continually trained learners.",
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
        )
        references[name] = measured["reference"]
        details[name] = measured
        target.write_text(json.dumps(references, indent=2))
        details_path.write_text(json.dumps(details, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
