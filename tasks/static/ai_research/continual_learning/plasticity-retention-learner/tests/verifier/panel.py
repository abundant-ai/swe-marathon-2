"""Loads the private panel of streams and builds the contract-check stream."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from plasticity_retention_runtime import (
    Dataset,
    Stream,
    StreamConfig,
    build_stream,
    load_dataset,
)

from verifier.contracts import EvaluationError
from verifier.scoring import Reference


@dataclass(frozen=True)
class PanelStream:
    """One private stream with its measurement settings and anchors.

    Attributes:
        stream: The stream to deliver.
        measured_tasks: Tasks measured as the task being taught.
        restarts: Number of times the learner continues in a new process.
        learner_seed: Seed given to the learner.
        reference: The stream's anchors.
    """

    stream: Stream
    measured_tasks: tuple[int, ...]
    restarts: int
    learner_seed: int
    reference: Reference


def stream_config(fields: dict) -> StreamConfig:
    """Build a StreamConfig from its JSON form."""
    values = dict(fields)
    values["hidden_sizes"] = tuple(values["hidden_sizes"])
    values["conv_channels"] = tuple(values.get("conv_channels", ()))
    return StreamConfig(**values)


def tail_tasks(n_tasks: int, fraction: float) -> tuple[int, ...]:
    """Return the indices of the last fraction of a stream's tasks, at least one."""
    count = max(1, math.ceil(n_tasks * fraction))
    return tuple(range(n_tasks - count, n_tasks))


def load_panel(private: Path) -> list[PanelStream]:
    """Read the private panel and its references.

    Args:
        private: Folder holding panel.json and datasets/.

    Returns:
        Every stream of the panel, in file order.

    Raises:
        EvaluationError: The panel, a dataset, or a stream's references are
            missing. Nothing can be scored without them.
    """
    try:
        entries = json.loads((private / "panel.json").read_text())["streams"]
    except (OSError, KeyError, ValueError) as error:
        raise EvaluationError(f"The private panel cannot be read: {error}") from error
    datasets: dict[str, Dataset] = {}
    panel: list[PanelStream] = []
    for entry in entries:
        config = stream_config(entry["config"])
        if config.dataset not in datasets:
            path = private / "datasets" / f"{config.dataset}.npz"
            if not path.is_file():
                raise EvaluationError(f"Missing private dataset: {config.dataset}")
            datasets[config.dataset] = load_dataset(path)
        anchors = entry.get("reference")
        if not anchors:
            raise EvaluationError(f"Stream {config.name} has no references")
        panel.append(
            PanelStream(
                stream=build_stream(config, datasets[config.dataset]),
                measured_tasks=tail_tasks(config.n_tasks, entry["tail_fraction"]),
                restarts=entry["restarts"],
                learner_seed=entry["learner_seed"],
                reference=Reference(**anchors),
            )
        )
    return panel


def contract_stream(seed: int = 0) -> Stream:
    """Build a small synthetic stream for checking the learner's contract.

    The data are noisy copies of ten random 12x12 patterns, so a working
    learner can learn each task within a few hundred examples.

    Args:
        seed: Seed for the patterns, the noise, and the stream.

    Returns:
        A six-task input-permutation stream for a one-hidden-layer network.
    """
    rng = np.random.default_rng([seed, 99])
    patterns = rng.integers(0, 255, size=(10, 1, 12, 12))

    def draw(count: int) -> tuple[np.ndarray, np.ndarray]:
        labels = rng.integers(0, 10, size=count)
        noisy = patterns[labels] + rng.normal(0, 40, size=(count, 1, 12, 12))
        return np.clip(noisy, 0, 255).astype(np.uint8), labels.astype(np.int64)

    train_x, train_y = draw(4000)
    test_x, test_y = draw(1000)
    dataset = Dataset("patterns", train_x, train_y, test_x, test_y, 10)
    config = StreamConfig(
        name="contract",
        dataset="patterns",
        kind="input_permutation",
        n_tasks=6,
        examples_per_task=640,
        batch_size=16,
        family="mlp",
        hidden_sizes=(64,),
        seed=seed,
        time_limit_seconds=300.0,
    )
    return build_stream(config, dataset)
