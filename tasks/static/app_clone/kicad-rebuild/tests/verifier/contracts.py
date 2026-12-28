"""Types shared by the verifier modules."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal


class EvaluationError(Exception):
    """Evaluation could not finish; no valid reward may be published."""


@dataclass(frozen=True)
class CheckResult:
    requirement: str
    status: Literal["passed", "failed", "skipped"]
    explanation: str
    metrics: Mapping[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class VerificationResult:
    passed: bool
    checks: tuple[CheckResult, ...]
    metrics: Mapping[str, float]


@dataclass(frozen=True)
class Test:
    """One recorded run (a line of tests.jsonl) and the checks of it that count."""

    record: str
    family: str
    checks: tuple[str, ...]
    seconds: float
    invariants: tuple[str, ...] = ()
    unstable: tuple[str, ...] = ()


@dataclass
class VerificationContext:
    app: Path  # the submission; compile.sh builds app/bin/kicad-cli
    dataset: Path  # tests.jsonl, records/, files/
    tests: tuple[Test, ...]
    output: Path  # report and reward
    uid: int  # unprivileged user that builds the submission
    gid: int
    workers: int
    build_timeout: float
    work: Path  # scratch space for run folders
    worker_uids: tuple[
        tuple[int, int], ...
    ] = ()  # unique (uid, gid) per parallel replay slot
    outcomes: dict = field(default_factory=dict)  # record -> {check: (passed, message)}
    deadline: float = float(
        "inf"
    )  # time.time() by which the runs must end; later ones fail
