"""Exercise trusted API exclusions separately from ordinary submission failures."""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import replace
from itertools import pairwise
from pathlib import Path
from typing import Any

import pytest
from verifier.application.generation import generate_question
from verifier.application.process import CommandResult
from verifier.checks.accuracy_inputs import AccuracyAnswers
from verifier.config import GenerationConfig
from verifier.contracts import (
    CandidateFailure,
    ProviderFailure,
    VerificationContext,
)
from verifier.onyx.evaluation import aggregate_onyx, grade_questions


@pytest.mark.parametrize("provider_failure", [True, False])
@pytest.mark.parametrize("recover", [True, False])
def test_question_retry_boundary(
    context: VerificationContext,
    monkeypatch: pytest.MonkeyPatch,
    provider_failure: bool,
    recover: bool,
) -> None:
    """Retry four times while distinguishing trusted outages from claimed outages.

    Args:
        context: Controlled workspace without live APIs.
        monkeypatch: Replace only the CLI transport.
        provider_failure: Whether trusted gateway evidence confirms the outage.
        recover: Whether the fourth attempt succeeds.
    """
    timeouts: list[float] = []

    def cli(*args: str, **kwargs: Any) -> CommandResult:
        """Fail three or four calls and optionally write the final answer.

        Args:
            args: Actual answer command arguments.
            kwargs: Remaining deadline supplied by the scheduler.

        Returns:
            Successful exit only after the configured recovery.
        """
        timeouts.append(kwargs["timeout"])
        time.sleep(0.01)
        if not recover or len(timeouts) < 4:
            error = ProviderFailure if provider_failure else CandidateFailure
            raise error("API authentication failed: simulated message")
        output = Path(args[args.index("--output") + 1])
        output.write_text(
            json.dumps(
                [
                    {
                        "question_id": 0,
                        "question": "Question",
                        "answer": "Answer",
                        "citations": [],
                    }
                ]
            )
        )
        return CommandResult(0, "", "")

    monkeypatch.setattr(context.app, "cli", cli)
    result = generate_question(context.app, GenerationConfig(1, 5, 3), 0, "Question")
    assert result.attempts == {0: 4}
    assert all(first > second for first, second in pairwise(timeouts))
    assert bool(result.records) == recover
    assert bool(result.api_failures) == (provider_failure and not recover)
    assert bool(result.errors) == (not provider_failure and not recover)


@pytest.mark.parametrize("failure_stage", ["generation", "judge"])
def test_api_failure_excludes_only_affected_question(
    context: VerificationContext,
    failure_stage: str,
) -> None:
    """Use a denominator of one after one confirmed failure among two questions.

    Args:
        context: Two private fixture questions and deterministic judge.
        failure_stage: Generation gateway or judge transport confirms the outage.
    """
    original = context.judge

    class OutageJudge:
        """Inject an exhausted provider error for the second question only."""

        def evaluate(self, case: Any, answer: dict[str, Any]) -> dict[str, Any]:
            """Return controlled metrics or a confirmed outage.

            Args:
                case: Original fixture question.
                answer: Parsed candidate answer.

            Returns:
                Deterministic fixture metrics.
            """
            if failure_stage == "judge" and case == context.cases[1]:
                raise ProviderFailure("Judge exhausted four API attempts")
            return original.evaluate(case, answer)

    context.judge = OutageJudge()
    rows = {
        index: {
            "answer": str(case.reference),
            "citations": [{"doc_id": f"private-{index}", "quote": str(case.reference)}],
        }
        for index, case in enumerate(context.cases)
    }
    results = asyncio.run(
        grade_questions(
            context,
            AccuracyAnswers(
                rows,
                {},
                0,
                {1: "Gateway exhausted four attempts"}
                if failure_stage == "generation"
                else {},
            ),
        )
    )
    assert len(results) == 1 and results[0]["cli_question_id"] == 0
    assert aggregate_onyx(results)["combined_correctness_completeness_score"] == 100
    report = json.loads((context.output_dir / "judgments.json").read_text())
    assert report["scored_questions"] == 1 and report["expected_questions"] == 2
    assert set(report["api_exclusions"]) == {"1"}


def test_candidate_failure_remains_zero_in_denominator(
    context: VerificationContext,
) -> None:
    """Keep two denominator entries when one application simply fails.

    Args:
        context: Two deterministic private questions.
    """
    case = context.cases[0]
    records = {
        0: {
            "answer": str(case.reference),
            "citations": [
                {"doc_id": "private-0", "quote": str(case.reference)},
            ],
        }
    }
    rows = asyncio.run(
        grade_questions(context, AccuracyAnswers(records, {1: "CLI crashed"}, 0))
    )
    assert len(rows) == 2
    assert aggregate_onyx(rows)["combined_correctness_completeness_score"] == 50


def test_zero_coverage_when_all_questions_are_excluded(
    context: VerificationContext,
) -> None:
    """Return no scored rows; aggregation then fails the run for low coverage.

    Args:
        context: Private questions whose trusted API calls all failed.
    """
    rows = asyncio.run(
        grade_questions(
            context,
            AccuracyAnswers(
                {},
                {},
                0,
                {index: "Exhausted API retries" for index in range(len(context.cases))},
            ),
        )
    )
    assert rows == []
    assert aggregate_onyx(rows)["combined_correctness_completeness_score"] == 0


def test_unanswerable_abstention_does_not_require_citations(
    context: VerificationContext,
) -> None:
    """Preserve a correct uncited abstention for a trusted unanswerable question.

    Args:
        context: Fixture with the original deterministic judge.
    """
    context.cases = (
        replace(
            context.cases[0],
            question_type="info_not_found",
            reference="Not answerable from these records.",
        ),
    )
    rows = asyncio.run(
        grade_questions(
            context,
            AccuracyAnswers(
                {
                    0: {"answer": context.cases[0].reference, "citations": []},
                },
                {},
                0,
            ),
        )
    )
    assert rows[0]["citation_error"] is None
    assert aggregate_onyx(rows)["combined_correctness_completeness_score"] == 100


@pytest.mark.parametrize(
    "citations",
    [
        [],
        [{"doc_id": "missing", "quote": "text"}],
        [{"doc_id": "private-1", "quote": "fabricated"}],
        [{"doc_id": f"missing-{n}", "quote": "x"} for n in range(200)],
    ],
)
def test_absent_or_unverifiable_citations_do_not_change_the_score(
    context: VerificationContext,
    citations: list[dict[str, str]],
) -> None:
    """Score an answer on its text whatever its citations say.

    Citations are neither checked nor limited for now: a missing citation, an
    unknown document ID, a quotation that is not in the document and a very
    long citation list are all judged like any other answer.

    Args:
        context: Two private questions with authoritative original documents.
        citations: Second answer's absent, unknown or fabricated citations.
    """
    records = {
        index: {
            "answer": str(case.reference),
            "citations": [
                {"doc_id": f"private-{index}", "quote": str(case.reference)},
            ],
        }
        for index, case in enumerate(context.cases)
    }
    records[1]["citations"] = citations
    rows = asyncio.run(grade_questions(context, AccuracyAnswers(records, {}, 0)))
    assert aggregate_onyx(rows)["combined_correctness_completeness_score"] == 100
    assert rows[0]["citation_error"] is None and rows[1]["citation_error"] is None
