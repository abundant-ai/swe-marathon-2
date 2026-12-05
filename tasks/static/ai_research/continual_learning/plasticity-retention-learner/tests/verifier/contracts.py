"""Typed records shared by the verifier's checks, runner, and scoring."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal


class CandidateFailure(Exception):
    """The submitted learner broke its contract; the affected item scores zero."""


class EvaluationError(Exception):
    """The evaluation itself failed; no reward may be published."""


@dataclass(frozen=True)
class CheckResult:
    """One requirement's outcome and supporting measurements."""

    requirement: str
    status: Literal["passed", "failed", "skipped"]
    explanation: str
    metrics: Mapping[str, float] = field(default_factory=dict)
    details: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class VerificationResult:
    """Completed evaluation, including explicit dependency skips."""

    passed: bool
    checks: tuple[CheckResult, ...]
    metrics: Mapping[str, float]


@dataclass(frozen=True)
class VerificationContext:
    """Paths, inputs, and limits for one evaluation.

    Attributes:
        submission: Restored learner package from the candidate's workspace.
        experiments: Restored experiment records from the candidate's workspace.
        private: Private panel, references, and datasets.
        output: Protected destination for the report and reward.
        sandbox: Root-owned directory that receives a read-only copy of the
            learner package for the worker to import.
        scratch: Directory under which per-worker writable folders are made.
        worker_uid: Unprivileged user the learner runs as, or None to run as
            the current user in local checks.
        worker_gid: Group of that user, or None.
        reader_uid: Unprivileged user the process that predicts from saved
            files runs as, different from worker_uid, or None in local checks.
        reader_gid: Group of that user, or None.
        device: Torch device string for the learner and the measurements.
        python: Interpreter used to start the worker.
        worker_script: World-readable script that serves one learner process.
        source_reviewer: Replacement for the live source review, taking the
            rendered input message and returning the structured review; None
            calls the pinned model.
    """

    submission: Path
    experiments: Path
    private: Path
    output: Path
    sandbox: Path
    scratch: Path
    worker_uid: int | None
    worker_gid: int | None
    device: str
    python: str
    worker_script: Path
    source_reviewer: Callable[[str], Any] | None = None
    reader_uid: int | None = None
    reader_gid: int | None = None
