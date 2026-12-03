"""Supplied runtime for continual learners: stream specification, network, and streams."""

from plasticity_retention_runtime.checkpoint import read_network_state
from plasticity_retention_runtime.measure import (
    StreamMeasurement,
    default_current_tasks,
    plan_reads,
    run_stream,
)
from plasticity_retention_runtime.networks import build_network, network_bytes
from plasticity_retention_runtime.spec import StreamSpec, state_limit_bytes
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
    "Dataset",
    "Stream",
    "StreamConfig",
    "StreamMeasurement",
    "StreamSpec",
    "Task",
    "build_network",
    "build_stream",
    "default_current_tasks",
    "load_dataset",
    "network_bytes",
    "plan_reads",
    "read_network_state",
    "run_stream",
    "spec_for",
    "state_limit_bytes",
]
