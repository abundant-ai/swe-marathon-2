"""The explicit list of requirement checks and what each depends on."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from verifier.checks.test_development_record import test_development_record
from verifier.checks.test_interface import test_interface, test_resume
from verifier.checks.test_no_storage import test_no_storage
from verifier.checks.test_source_review import test_source_review
from verifier.checks.test_streams import test_streams
from verifier.contracts import CheckResult, VerificationContext


@dataclass(frozen=True)
class RegisteredCheck:
    """A check and the requirements that must pass before it can run."""

    requirement: str
    run: Callable[[VerificationContext], CheckResult]
    prerequisites: tuple[str, ...] = ()


REGISTRY: tuple[RegisteredCheck, ...] = (
    RegisteredCheck("interface", test_interface),
    RegisteredCheck("resume", test_resume, ("interface",)),
    RegisteredCheck("no_storage", test_no_storage, ("interface",)),
    RegisteredCheck("streams", test_streams, ("interface", "resume", "no_storage")),
    # After the streams, so that the review knows which code ran on them.
    RegisteredCheck("source_review", test_source_review, ("interface",)),
    RegisteredCheck("development_record", test_development_record),
)
