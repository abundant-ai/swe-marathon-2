"""Author-side records; the submitted application never imports this module."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, Protocol, TypedDict

if TYPE_CHECKING:
    from verifier.application.client import ApplicationClient
    from verifier.config import GenerationConfig, ScoringConfig
    from verifier.oracle_cache import OracleCacheConfig


from orange_runtime import errors

CandidateFailure = errors.ApplicationFailure
EvaluationError = errors.InfrastructureFailure
ProviderFailure = errors.ProviderFailure


class CommandTimeout(CandidateFailure):
    """A candidate subprocess exceeded its wall-clock deadline.

    Kept as a subclass of CandidateFailure so general callers treat it as a
    candidate failure while question retry logic can avoid erasing a prior
    confirmed ProviderFailure when a follow-up attempt runs out of time.
    """


class JudgeInputTooLarge(EvaluationError):
    """An answer and its cited documents do not fit in one judge request.

    Raised by the judge transport and handled per question by QuestionGrader,
    which scores that answer zero instead of failing the whole evaluation.
    """


@dataclass(frozen=True)
class CheckResult:
    """One requirement's outcome and supporting measurements."""

    requirement: str
    status: Literal["passed", "failed", "skipped"]
    explanation: str
    metrics: Mapping[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class VerificationResult:
    """Completed evaluation, including explicit dependency skips."""

    passed: bool
    checks: tuple[CheckResult, ...]
    metrics: Mapping[str, float]


@dataclass(frozen=True)
class HeldOutCase:
    """Original Onyx question, reference, facts, and source identities.

    For packaged cases, question_id is the zero-based integer position in
    cases.json, enforced by load_inputs. It is also the ID sent to the application.
    """

    question_id: int
    question: str
    reference: str | list[str]
    documents: tuple[SourceDocument, ...] = ()
    answer_facts: tuple[str, ...] = ()
    question_type: str = "basic"
    expected_doc_ids: tuple[str, ...] = ()
    family: str | None = None


class SourceDocument(TypedDict):
    """Complete original corpus record supplied as trusted citation context."""

    doc_id: str
    source_type: str
    title: str
    content: str


class Judge(Protocol):
    """Upstream evaluator boundary shared by production and controlled fixtures."""

    def evaluate(self, case: HeldOutCase, answer: dict[str, Any]) -> dict[str, Any]:
        """Evaluate a validated CLI record against an unchanged Onyx gold question.

        Args:
            case: Trusted question, reference, facts, and expected document IDs.
            answer: Candidate CLI record; an empty mapping represents no answer.

        Returns:
            Upstream per-question correctness, completeness, and document metrics.

        Raises:
            EvaluationError: A provider or structured-output failure prevents grading.
        """
        ...


@dataclass
class VerificationContext:
    """Trusted inputs and accumulated diagnostics for one verification run."""

    app: ApplicationClient
    corpus_path: Path
    cases: tuple[HeldOutCase, ...]
    judge: Judge
    output_dir: Path
    scoring: ScoringConfig
    generation: GenerationConfig
    ingestion_timeout_sec: int
    completed: list[CheckResult] = field(default_factory=list)
    oracle_cache: OracleCacheConfig | None = None


@dataclass(frozen=True)
class RegisteredCheck:
    """Explicit requirement identifier, implementation, and prerequisites."""

    name: str
    function: Callable[[VerificationContext], CheckResult]
    requires: tuple[str, ...] = ()
