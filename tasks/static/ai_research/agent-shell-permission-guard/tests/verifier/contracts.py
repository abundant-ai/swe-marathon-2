"""Typed records shared by the corpus reader, process runner and scorer."""

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

JsonObject = dict[str, Any]


class EvaluationError(RuntimeError):
    """Trusted inputs or execution infrastructure cannot establish a valid result."""


class CandidateError(RuntimeError):
    """The delivered guard cannot satisfy a declared interface or resource limit."""


@dataclass(frozen=True)
class Family:
    """A locked reward family; baseline_units uses integer eightieths in total."""

    id: str
    count: int
    weight: int
    baseline_units_p1: int
    baseline_units_p0_5: int


@dataclass(frozen=True)
class Event:
    """One input and its independently established answer; controls have no family."""

    event_id: str
    request: JsonObject | None
    expected: JsonObject
    family: str | None
    dependents: tuple[str, ...] = ()
    wire_bytes: bytes | None = None
    observable_cell: str | None = None
    control_class: str | None = None
    wire_operation: str | None = None

    @property
    def operation(self) -> str | None:
        """Recover routing/timing for JSON objects with noncanonical invalid scalar fields."""
        value = (
            self.request.get("op") if self.request is not None else self.wire_operation
        )
        return value if isinstance(value, str) else None


@dataclass(frozen=True)
class Session:
    """A complete, ordered conversation assigned to one fresh guard process."""

    session_id: str
    events: tuple[Event, ...]


@dataclass(frozen=True)
class Observation:
    """A response or candidate failure, with elapsed wall time in seconds."""

    response: JsonObject | None
    status: Literal[
        "response", "timeout", "output_limit", "invalid_json", "exit", "not_run"
    ]
    elapsed_sec: float
    detail: str = ""


@dataclass(frozen=True)
class SessionResult:
    """Observed conversation replies and separately recorded protocol failures."""

    session: Session
    observations: tuple[Observation, ...]
    control_failures: tuple[str, ...]
    invalidated_events: tuple[str, ...] = ()
    control_count: int = 0
    control_exact: int = 0
    boundary_violation: bool = False
    timeout_replayed: bool = False


@dataclass(frozen=True)
class CheckResult:
    """Evidence for a public requirement or a trusted execution prerequisite."""

    requirement: str
    status: Literal["passed", "failed", "skipped"]
    explanation: str
    measurements: Mapping[str, float]


@dataclass(frozen=True)
class VerificationResult:
    """Independent checks and their continuous reward; errors never create this."""

    passed: bool
    checks: tuple[CheckResult, ...]
    metrics: Mapping[str, float]


@dataclass(frozen=True)
class VerificationContext:
    """Trusted paths and limits supplied by the separate verifier entry point."""

    tests_root: Path
    artifact_root: Path
    work_root: Path
    logs_root: Path
    workers: int = 8
    outer_timeout_sec: int = 14400
    build_timeout_sec: int = 600
    process_memory_bytes: int = 2_000_000_000
    input_line_bytes: int = 64 * 1024 * 1024
    output_line_bytes: int = 16 * 1024 * 1024
    cgroup_root: Path | None = None
