"""Streams are reproducible and do not mark where tasks change."""

from __future__ import annotations

import dataclasses

import numpy as np
import torch
from plasticity_retention_runtime import (
    Dataset,
    StreamConfig,
    StreamSpec,
    build_stream,
    plan_reads,
    spec_for,
)
from plasticity_retention_runtime.measure import save_points


def config(kind: str, **changes: object) -> StreamConfig:
    """Return a small stream definition of the given kind."""
    base = StreamConfig(
        name=kind,
        dataset="patterns",
        kind=kind,
        n_tasks=5,
        examples_per_task=200,
        batch_size=16,
        family="mlp",
        hidden_sizes=(32,),
        classes_per_task=2,
        seed=3,
    )
    return dataclasses.replace(base, **changes)


def test_same_definition_gives_the_same_stream(patterns: Dataset) -> None:
    """Two builds of one definition deliver identical batches and test sets."""
    first = build_stream(config("input_permutation"), patterns)
    second = build_stream(config("input_permutation"), patterns)
    for index in (0, first.n_batches // 2, first.n_batches - 1):
        assert torch.equal(first.batch(index)[0], second.batch(index)[0])
        assert torch.equal(first.batch(index)[1], second.batch(index)[1])
    assert torch.equal(first.test_set(2)[0], second.test_set(2)[0])


def test_task_lengths_vary_and_batches_span_tasks(patterns: Dataset) -> None:
    """Task changes are unevenly spaced and do not fall on batch edges."""
    stream = build_stream(config("input_permutation", n_tasks=12), patterns)
    lengths = {task.end_example - task.first_example for task in stream.tasks}
    assert len(lengths) > 1
    inside = [t.end_example % stream.config.batch_size != 0 for t in stream.tasks[:-1]]
    assert any(inside)


def test_every_batch_but_the_last_is_full(patterns: Dataset) -> None:
    """No short batch marks the end of a task."""
    stream = build_stream(config("class_incremental"), patterns)
    sizes = [len(stream.batch(i)[1]) for i in range(stream.n_batches)]
    assert set(sizes[:-1]) == {stream.config.batch_size}


def test_inputs_and_labels_follow_the_documented_layout(patterns: Dataset) -> None:
    """Inputs are float32 in [0, 1] and labels are valid output units."""
    for kind in ("input_permutation", "class_incremental", "label_reassignment"):
        stream = build_stream(config(kind), patterns)
        inputs, labels = stream.batch(1)
        assert inputs.dtype == torch.float32 and inputs.shape[1:] == (1, 12, 12)
        assert 0.0 <= float(inputs.min()) and float(inputs.max()) <= 1.0
        assert labels.dtype == torch.int64
        assert 0 <= int(labels.min()) and int(labels.max()) < stream.n_outputs


def test_class_incremental_tasks_use_disjoint_outputs(patterns: Dataset) -> None:
    """Each class-incremental task brings output units no other task uses."""
    stream = build_stream(config("class_incremental"), patterns)
    used = [set(np.flatnonzero(task.label_map >= 0)) for task in stream.tasks]
    assert all(not (a & b) for i, a in enumerate(used) for b in used[i + 1 :])
    assert stream.compatible


def test_label_reassignment_is_marked_contradictory(patterns: Dataset) -> None:
    """Reassignment streams have no retention reads."""
    stream = build_stream(config("label_reassignment", n_tasks=8), patterns)
    assert not stream.compatible
    assert plan_reads(stream, range(8)).earlier == {}


def test_specification_carries_only_the_documented_fields(patterns: Dataset) -> None:
    """The learner is told nothing about task count, task length, or stream kind."""
    spec = spec_for(build_stream(config("input_permutation"), patterns), "cpu")
    assert {field.name for field in dataclasses.fields(StreamSpec)} == {
        "input_shape",
        "n_outputs",
        "family",
        "hidden_sizes",
        "conv_channels",
        "device",
        "state_limit_bytes",
        "time_limit_seconds",
    }
    assert spec.state_limit_bytes > 0


def test_saves_fall_on_a_regular_grid(patterns: Dataset) -> None:
    """Saves are evenly spaced, and each read precedes its task's end by less than one interval."""
    stream = build_stream(config("input_permutation", n_tasks=12), patterns)
    plan = plan_reads(stream, range(12))
    points = save_points(plan, stream.n_batches)
    assert all(point % plan.save_every == 0 for point in points[:-1])
    for point, tasks in plan.current.items():
        for task in tasks:
            end = stream.batches_until_task_ends(task)
            assert point in points and 0 <= end - point < plan.save_every
