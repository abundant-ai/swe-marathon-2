"""Types shared by the verifier modules."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, Mapping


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


@dataclass
class VerificationContext:
    app: Path                 # the submission; compile.sh builds app/bin/<program>
    dataset: Path             # tests.jsonl, records/, files/
    tests: tuple[Test, ...]
    output: Path              # report and reward
    uid: int                  # unprivileged user that builds and runs the submission
    gid: int
    workers: int
    build_timeout: float
    work: Path                # scratch space for run folders
    programs: tuple[str, ...] = ()   # the programs this step asks compile.sh to build
    library: bool = False            # the step asks for libproj and proj.h (C API tests)
    api_driver: Path | None = None   # driver source, compiled against the submitted library
    executables: dict = field(default_factory=dict)   # program -> path, beyond app/bin
    outcomes: dict = field(default_factory=dict)   # record -> {check: (passed, message)}
