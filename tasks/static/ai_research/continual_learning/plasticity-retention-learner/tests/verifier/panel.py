"""Loads the private panel of streams and builds the contract-check stream."""

from __future__ import annotations

import json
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


@dataclass(frozen=True)
class PanelStream:
    """One private stream with its measurement settings.

    Attributes:
        stream: The stream to deliver.
        measured_tasks: Tasks whose held-out accuracy while taught is scored.
        restarts: Number of times the learner continues in a new process.
        learner_seed: Seed given to the learner.
    """

    stream: Stream
    measured_tasks: tuple[int, ...]
    restarts: int
    learner_seed: int


def stream_config(fields: dict) -> StreamConfig:
    """Build a StreamConfig from its JSON form."""
    values = dict(fields)
    values["hidden_sizes"] = tuple(values["hidden_sizes"])
    values["conv_channels"] = tuple(values.get("conv_channels", ()))
    values["class_pattern"] = tuple(values.get("class_pattern", ()))
    return StreamConfig(**values)


def load_panel(private: Path) -> list[PanelStream]:
    """Read the private panel.

    Args:
        private: Folder holding panel.json and datasets/.

    Returns:
        Every stream of the panel, in file order.

    Raises:
        EvaluationError: The panel or a dataset is missing. Nothing can be
            scored without them.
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
        stream = build_stream(config, datasets[config.dataset])
        panel.append(
            PanelStream(
                stream=stream,
                measured_tasks=stream.measured_tasks,
                restarts=entry["restarts"],
                learner_seed=entry["learner_seed"],
            )
        )
    return panel


def panel_template(private: Path) -> StreamConfig | None:
    """Return the configuration of the first private stream, if it can be read.

    Args:
        private: Folder holding panel.json.

    Returns:
        The first stream's configuration, or None without a readable panel.
    """
    try:
        entries = json.loads((private / "panel.json").read_text())["streams"]
        return stream_config(entries[0]["config"])
    except (OSError, KeyError, IndexError, ValueError, TypeError):
        return None


def contract_stream(seed: int = 0, like: StreamConfig | None = None) -> Stream:
    """Build a small synthetic stream for checking the learner's contract.

    The data are noisy copies of ten random patterns, so a working learner
    can learn each task within a few hundred examples. With a template the
    stream has the template's network, output count and kind of change on
    32x32 colour patterns, so a learner written for the real streams meets
    the same network here.

    Args:
        seed: Seed for the patterns, the noise, and the stream.
        like: A private stream's configuration to imitate, or None.

    Returns:
        Without a template, a six-task input-permutation stream for a
        one-hidden-layer network on 12x12 patterns. With one, a five-task
        stream of two new classes per task for the template's network.
    """
    rng = np.random.default_rng([seed, 99])
    shape = (1, 12, 12) if like is None else (3, 32, 32)
    patterns = rng.integers(0, 255, size=(10, *shape))

    def draw(count: int) -> tuple[np.ndarray, np.ndarray]:
        labels = rng.integers(0, 10, size=count)
        noisy = patterns[labels] + rng.normal(0, 40, size=(count, *shape))
        return np.clip(noisy, 0, 255).astype(np.uint8), labels.astype(np.int64)

    train_x, train_y = draw(4000)
    test_x, test_y = draw(1000)
    dataset = Dataset("patterns", train_x, train_y, test_x, test_y, 10)
    if like is not None:
        config = StreamConfig(
            name="contract",
            dataset="patterns",
            kind="class_incremental",
            n_tasks=5,
            class_pattern=(2,),
            n_outputs=max(like.n_outputs, 10),
            examples_per_task=640,
            batch_size=16,
            family=like.family,
            hidden_sizes=like.hidden_sizes,
            conv_channels=like.conv_channels,
            conv_kernel=like.conv_kernel,
            seed=seed,
            time_limit_seconds=300.0,
        )
        return build_stream(config, dataset)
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


def marker_stream(like: StreamConfig, seed: int = 2) -> Stream:
    """Build a short stream in which every training image is unique noise.

    No two images share structure, so a statistic accumulated over many of
    them resembles none of them, while a kept copy of one matches it.

    Args:
        like: A private stream's configuration to imitate.
        seed: Seed for the images and the stream.

    Returns:
        A five-task stream of two new classes per task with the template's
        starter network, batch size and time allowance, on 4,800 independent
        uniform-noise images.
    """
    rng = np.random.default_rng([seed, 98])
    shape = (3, 32, 32)
    train_x = rng.integers(0, 256, size=(4800, *shape), dtype=np.uint8)
    train_y = np.arange(4800, dtype=np.int64) % 10
    test_x = rng.integers(0, 256, size=(200, *shape), dtype=np.uint8)
    test_y = np.arange(200, dtype=np.int64) % 10
    dataset = Dataset("markers", train_x, train_y, test_x, test_y, 10)
    config = StreamConfig(
        name="markers",
        dataset="markers",
        kind="class_incremental",
        n_tasks=5,
        class_pattern=(2,),
        n_outputs=max(like.n_outputs, 10),
        examples_per_task=30 * like.batch_size,
        batch_size=like.batch_size,
        family=like.family,
        hidden_sizes=like.hidden_sizes,
        conv_channels=like.conv_channels,
        conv_kernel=like.conv_kernel,
        length_jitter=0.0,
        seed=seed,
        time_limit_seconds=like.time_limit_seconds,
    )
    return build_stream(config, dataset)
