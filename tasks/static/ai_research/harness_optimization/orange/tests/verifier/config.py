"""Typed scoring policy supplied by the trusted verifier environment."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from verifier.contracts import EvaluationError


@dataclass(frozen=True)
class GenerationConfig:
    """Trusted worker capacity and wall-clock deadline per question."""

    concurrency: int
    timeout_sec: int
    retries: int

    def __post_init__(self) -> None:
        """Reject missing capacity or invalid deadlines before starting work.

        Raises:
            EvaluationError: Any setting is not a positive integer.
        """
        if (
            type(self.retries) is not int
            or self.retries < 0
            or any(
                type(value) is not int or value < 1
                for value in (self.concurrency, self.timeout_sec)
            )
        ):
            raise EvaluationError(
                "Generation concurrency and timeout must be positive integers; retries must be nonnegative"
            )


def load_generation_config(environment: Mapping[str, str]) -> GenerationConfig:
    """Read required generation limits from the trusted startup environment.

    Args:
        environment: Verifier settings, never candidate-controlled configuration.

    Returns:
        Validated limits shared by all question workers.

    Raises:
        EvaluationError: A required setting is missing or invalid.
    """
    try:
        return GenerationConfig(
            concurrency=int(environment["ORANGE_EVAL_GENERATION_CONCURRENCY"]),
            timeout_sec=int(environment["ORANGE_EVAL_GENERATION_TIMEOUT_SEC"]),
            retries=int(environment["ORANGE_EVAL_QUESTION_RETRIES"]),
        )
    except (KeyError, ValueError) as exc:
        raise EvaluationError("Missing or invalid generation configuration") from exc


@dataclass(frozen=True)
class ScoringConfig:
    """Question scheduling and the share of questions a run must score.

    There are no weights. A run that scores less than min_coverage_percent of
    its questions cannot be evaluated and publishes no reward.
    """

    question_concurrency: int
    min_coverage_percent: float = 95.0

    def __post_init__(self) -> None:
        """Reject an invalid worker limit or threshold before any model calls."""
        if type(self.question_concurrency) is not int or self.question_concurrency < 1:
            raise EvaluationError("Question concurrency must be a positive integer")
        if not 0 < self.min_coverage_percent <= 100:
            raise EvaluationError(
                "Minimum coverage must be above 0 and at most 100 percent"
            )


def load_scoring_config(environment: Mapping[str, str]) -> ScoringConfig:
    """Read the trusted question-worker limit and minimum scored coverage.

    Args:
        environment: Verifier-only runner settings.

    Returns:
        Validated question concurrency and minimum coverage. The minimum is 95
        percent unless ORANGE_EVAL_MIN_COVERAGE_PERCENT overrides it.

    Raises:
        EvaluationError: A setting is missing, malformed, or out of range.
    """
    try:
        return ScoringConfig(
            int(environment["ORANGE_EVAL_QUESTION_CONCURRENCY"]),
            float(environment.get("ORANGE_EVAL_MIN_COVERAGE_PERCENT", "95")),
        )
    except (KeyError, ValueError) as exc:
        raise EvaluationError("Missing or invalid scoring configuration") from exc


def load_ingestion_timeout(environment: Mapping[str, str]) -> int:
    """Read the full-corpus CLI ingestion budget from trusted configuration.

    Args:
        environment: Verifier settings supplied by the runner, not the application.

    Returns:
        Positive wall-clock timeout in seconds.

    Raises:
        EvaluationError: The explicit budget is missing, nonnumeric, or nonpositive.
    """
    try:
        value = int(environment["ORANGE_EVAL_INGEST_TIMEOUT_SEC"])
        if value < 1:
            raise ValueError("Timeout must be positive")
        return value
    except (KeyError, ValueError) as exc:
        raise EvaluationError("Missing or invalid ingestion timeout") from exc
