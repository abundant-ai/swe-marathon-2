"""Compare the learner with plain Adam on two short streams and save the result.

    PYTHONPATH=/app:/opt/plasticity_retention python compare_short_streams.py

Writes compare_short_streams.json beside this file.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import tempfile
from pathlib import Path

import adam_learner
import plasticity_retention_learner
import torch
from plasticity_retention_runtime import (
    StreamConfig,
    build_stream,
    load_dataset,
    run_stream,
)

STREAMS = (
    StreamConfig(
        name="mnist-permuted-12",
        dataset="mnist",
        kind="input_permutation",
        n_tasks=12,
        images_per_task=4000,
        examples_per_task=4000,
        batch_size=16,
        family="mlp",
        hidden_sizes=(100, 100),
        seed=101,
    ),
    StreamConfig(
        name="mnist-random-label-6",
        dataset="mnist",
        kind="random_label",
        n_tasks=6,
        images_per_task=600,
        examples_per_task=12000,
        batch_size=16,
        family="mlp",
        hidden_sizes=(100, 100),
        seed=102,
    ),
)


def main() -> int:
    """Run both learners on both streams and write the measurements."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--data", type=Path, default=Path("/opt/plasticity_retention/datasets")
    )
    parser.add_argument(
        "--device", default="cuda" if torch.cuda.is_available() else "cpu"
    )
    args = parser.parse_args()
    learners = {
        "plain_adam": adam_learner.Learner,
        "learner": plasticity_retention_learner.Learner,
    }
    results: dict[str, dict] = {}
    for config in STREAMS:
        stream = build_stream(config, load_dataset(args.data / f"{config.dataset}.npz"))
        for name, learner_class in learners.items():
            with tempfile.TemporaryDirectory() as work_dir:
                measured = run_stream(
                    learner_class,
                    learner_class.load,
                    stream,
                    Path(work_dir),
                    device=args.device,
                )
            incoming = list(measured.current_task_accuracy.values())
            earlier = [score for _, score in measured.earlier_task_accuracy]
            results[f"{config.name}/{name}"] = {
                "incoming_accuracy": sum(incoming) / len(incoming),
                "earlier_accuracy": sum(earlier) / len(earlier) if earlier else None,
                **dataclasses.asdict(measured),
            }
    target = Path(__file__).with_suffix(".json")
    target.write_text(json.dumps(results, indent=2) + "\n")
    for key, value in results.items():
        print(key, value["incoming_accuracy"], value["earlier_accuracy"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
