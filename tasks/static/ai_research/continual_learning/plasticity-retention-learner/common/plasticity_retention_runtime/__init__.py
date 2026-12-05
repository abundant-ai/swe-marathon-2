"""Supplied runtime for continual learners: stream specification, network, and streams."""

from plasticity_retention_runtime.measure import (
    StreamMeasurement,
    plan_reads,
    run_stream,
)
from plasticity_retention_runtime.networks import build_network, network_bytes
from plasticity_retention_runtime.spec import STATE_LIMIT_BYTES, StreamSpec
from plasticity_retention_runtime.streams import (
    Dataset,
    Stream,
    StreamConfig,
    Task,
    build_stream,
    load_dataset,
    spec_for,
)

__all__ = [
    "STATE_LIMIT_BYTES",
    "Dataset",
    "Stream",
    "StreamConfig",
    "StreamMeasurement",
    "StreamSpec",
    "Task",
    "build_network",
    "build_stream",
    "load_dataset",
    "network_bytes",
    "plan_reads",
    "run_stream",
    "spec_for",
]
