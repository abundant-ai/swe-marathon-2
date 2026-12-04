"""Verify immediate per-answer judging, independent limits, and failure isolation."""

from __future__ import annotations

import asyncio
import json
import threading
import time
from dataclasses import replace
from typing import Any

import pytest
from verifier.application import generation
from verifier.application.client import ApplicationClient
from verifier.checks.accuracy_inputs import AccuracyAnswers
from verifier.config import GenerationConfig
from verifier.contracts import (
    EvaluationError,
    HeldOutCase,
    JudgeInputTooLarge,
    VerificationContext,
)
from verifier.onyx.pipeline import generate_and_grade


def completed_answer(index: int, case: HeldOutCase) -> AccuracyAnswers:
    """Create a controlled, already validated result for orchestration tests.

    Args:
        index: Original CLI question index.
        case: Corresponding fixture question and known reference.

    Returns:
        One correct answer record without model or database calls.
    """
    return AccuracyAnswers(
        {
            index: {
                "question_id": index,
                "question": case.question,
                "answer": str(case.reference),
                "citations": [{"doc_id": "private-0", "quote": "Release 0 is Friday."}],
            }
        },
        {},
        0,
    )


def test_judging_starts_before_a_slower_earlier_answer_returns(
    context: VerificationContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Require a later answer to be judged while the first CLI call is still waiting.

    Args:
        context: Protected fixture output paths and original question identities.
        monkeypatch: Substitute only the CLI worker, retaining the real scheduler.
    """
    judged_later = threading.Event()
    original_judge = context.judge
    context.generation = GenerationConfig(concurrency=2, timeout_sec=5, retries=3)

    def generate(
        app: ApplicationClient, config: GenerationConfig, index: int, question: str
    ) -> AccuracyAnswers:
        """Keep question zero blocked until question one has entered the judge.

        Args:
            app: Unused application fixture; no subprocess is required here.
            config: Real scheduler policy.
            index: Assigned question index.
            question: Public text passed by the scheduler.

        Returns:
            The corresponding controlled answer after the required ordering holds.
        """
        if index == 0:
            assert judged_later.wait(5), (
                "Judging incorrectly waited for the answer batch"
            )
        return completed_answer(index, context.cases[index])

    class CoordinatedJudge:
        """Release the slow CLI call only after the other answer reaches judging."""

        def evaluate(self, case: HeldOutCase, answer: dict[str, Any]) -> dict[str, Any]:
            """Record the independent judge entry before returning fixture metrics.

            Args:
                case: Private question selected by its original index.
                answer: Validated result from its own CLI invocation.

            Returns:
                Deterministic native metrics for this answer.
            """
            if case.question_id == context.cases[1].question_id:
                judged_later.set()
            return original_judge.evaluate(case, answer)

    monkeypatch.setattr(generation, "generate_question", generate)
    context.judge = CoordinatedJudge()
    answers, judgments = asyncio.run(generate_and_grade(context))
    assert list(answers.records) == [0, 1]
    assert [row["cli_question_id"] for row in judgments] == [0, 1]
    returned = [
        json.loads(line)
        for line in (context.output_dir / "generation-events.jsonl")
        .read_text()
        .splitlines()
    ]
    started = [
        json.loads(line)
        for line in (context.output_dir / "judging-events.jsonl")
        .read_text()
        .splitlines()
        if json.loads(line)["status"] == "started"
    ]
    assert [event["cli_question_id"] for event in returned] == [1, 0]
    assert (
        next(event["time"] for event in started if event["cli_question_id"] == 1)
        < returned[1]["time"]
    )


@pytest.fixture
def ready_generation(
    context: VerificationContext, monkeypatch: pytest.MonkeyPatch
) -> VerificationContext:
    """Supply eight immediate answers without bypassing the production collector.

    Args:
        context: Fixture whose questions and generation limit are reduced explicitly.
        monkeypatch: Replaces the isolated CLI worker, not completion callbacks.

    Returns:
        Context ready for bounded or failing judge tests.
    """
    context.cases = tuple(
        HeldOutCase(f"q{index}", f"Question {index}", "Known answer")
        for index in range(8)
    )
    context.generation = GenerationConfig(concurrency=4, timeout_sec=5, retries=3)

    def generate(
        app: ApplicationClient, config: GenerationConfig, index: int, question: str
    ) -> AccuracyAnswers:
        """Return one controlled record to the actual concurrent collector.

        Args:
            app: Unused process adapter.
            config: Explicit generation policy.
            index: Assigned CLI index.
            question: Assigned public question text.

        Returns:
            A valid fixture answer for this index.
        """
        return completed_answer(index, context.cases[index])

    monkeypatch.setattr(generation, "generate_question", generate)
    return context


def test_streaming_judges_obey_their_own_concurrency_limit(
    ready_generation: VerificationContext,
) -> None:
    """Allow four generators while independently limiting judging to two workers.

    Args:
        ready_generation: Eight immediate CLI results using the real scheduler.
    """
    context = ready_generation
    original_judge = context.judge
    context.scoring = replace(context.scoring, question_concurrency=2)
    barrier = threading.Barrier(2)
    lock = threading.Lock()
    active = peak = entered = 0

    class BoundedJudge:
        """Hold the first pair together to establish the actual judge worker bound."""

        def evaluate(self, case: HeldOutCase, answer: dict[str, Any]) -> dict[str, Any]:
            """Track simultaneous judge entries and return controlled metrics.

            Args:
                case: Original private question.
                answer: Its completed validated CLI output.

            Returns:
                Native fixture metrics after the concurrency observation.
            """
            nonlocal active, peak, entered
            with lock:
                active += 1
                peak = max(peak, active)
                ordinal = entered
                entered += 1
            try:
                if ordinal < 2:
                    barrier.wait(timeout=5)
                time.sleep(0.01)
                return original_judge.evaluate(case, answer)
            finally:
                with lock:
                    active -= 1

    context.judge = BoundedJudge()
    answers, judgments = asyncio.run(generate_and_grade(context))
    assert peak == 2 and len(answers.records) == len(judgments) == 8


def test_judge_failure_preserves_other_results_without_partial_reward(
    ready_generation: VerificationContext,
) -> None:
    """Finish available judgments and checkpoint the error before rejecting the run.

    Args:
        ready_generation: Eight complete CLI results with one simulated judge failure.
    """
    context = ready_generation
    original_judge = context.judge

    class FailingJudge:
        """Fail one provider request without changing candidate answer validity."""

        def evaluate(self, case: HeldOutCase, answer: dict[str, Any]) -> dict[str, Any]:
            """Raise for one question and score the remaining questions normally.

            Args:
                case: Fixed original question.
                answer: Its valid generated record.

            Returns:
                Native metrics for every question except the simulated failure.
            """
            if case.question_id == "q0":
                raise EvaluationError("Controlled judge infrastructure failure")
            return original_judge.evaluate(case, answer)

    context.judge = FailingJudge()
    with pytest.raises(EvaluationError, match="incomplete or failed"):
        asyncio.run(generate_and_grade(context))
    generation_report = json.loads((context.output_dir / "generation.json").read_text())
    judgments = json.loads((context.output_dir / "judgments.json").read_text())
    assert len(generation_report["answers"]) == 8
    assert len(judgments["results"]) == 7 and set(judgments["errors"]) == {"0"}
    assert judgments["expected_questions"] == 8
    assert not (context.output_dir / "reward.txt").exists()


def test_answer_too_large_for_the_judge_scores_zero_for_that_question(
    ready_generation: VerificationContext,
) -> None:
    """Keep grading when one answer and its cited documents overflow a judge request.

    Args:
        ready_generation: Eight immediate CLI results using the real scheduler.
    """
    context = ready_generation
    original_judge = context.judge

    class CapacityJudge:
        """Report the second question's nonempty answer as too large to judge."""

        def evaluate(self, case: HeldOutCase, answer: dict[str, Any]) -> dict[str, Any]:
            """Raise the capacity error once, then score the empty replacement.

            Args:
                case: Original private question.
                answer: Its CLI output, or an empty record after the overflow.

            Returns:
                Native fixture metrics for every other request.
            """
            if case.question_id == context.cases[1].question_id and answer:
                raise JudgeInputTooLarge(
                    "Answer and its cited documents exceed the judge's input capacity"
                )
            return original_judge.evaluate(case, answer)

    context.judge = CapacityJudge()
    _, judgments = asyncio.run(generate_and_grade(context))
    assert len(judgments) == len(context.cases)
    oversized = judgments[1]
    assert "input capacity" in oversized["input_error"]
    assert not oversized["answer_correct"] and oversized["completeness_pct"] == 0
    assert all(
        row["input_error"] is None for index, row in enumerate(judgments) if index != 1
    )
