"""Concurrent CLI answer generation with independent deadlines and output validation."""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

from verifier.application.client import ApplicationClient
from verifier.checks.accuracy_inputs import AccuracyAnswers, validate_accuracy_answers
from verifier.config import GenerationConfig
from verifier.contracts import (
    CandidateFailure,
    CommandTimeout,
    ProviderFailure,
    VerificationContext,
)

AnswerCallback = Callable[[int, AccuracyAnswers], None]


def generate_question(
    app: ApplicationClient, config: GenerationConfig, index: int, question: str
) -> AccuracyAnswers:
    """Run one question through the CLI, validating only its own answer records.

    Args:
        app: Candidate process adapter sharing the already ingested index.
        config: Deadline measured from process launch, excluding queue wait.
        index: Original question ID, retained across independent CLI invocations.
        question: Public question text without reference answers.

    Returns:
        Validated answer or a question-local failure. Late output from a failed
        process is never accepted; the process adapter terminates its group.
    """
    questions = app.write_json(
        f"evaluation-question-{index}.json",
        [{"question_id": index, "question": question}],
    )
    output = app.inputs / f"evaluation-answer-{index}.json"
    deadline = time.monotonic() + config.timeout_sec
    failure = "Question deadline exceeded"
    api_failure: str | None = None
    attempts = 0
    for attempt in range(config.retries + 1):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        attempts = attempt + 1
        output.unlink(missing_ok=True)
        try:
            app.cli(
                "answer",
                "--questions",
                str(questions),
                "--output",
                str(output),
                timeout=remaining,
            )
            api_failure = None
            answers = validate_accuracy_answers(
                app.read_json(output), {index: question}
            )
            if answers.unassigned_records or index not in answers.records:
                failure = answers.errors.get(
                    index, "Unexpected or missing answer record ID"
                )
                continue
            return AccuracyAnswers(answers.records, {}, 0, attempts={index: attempts})
        except ProviderFailure as exc:
            api_failure = str(exc)
        except CandidateFailure as exc:
            if not (api_failure and isinstance(exc, CommandTimeout)):
                api_failure = None
            failure = f"Answer generation failed: {exc}"
    if api_failure:
        return AccuracyAnswers({}, {}, 0, {index: api_failure}, {index: attempts})
    return AccuracyAnswers({}, {index: failure}, 0, attempts={index: attempts})


def save_generation(context: VerificationContext, answers: AccuracyAnswers) -> None:
    """Atomically checkpoint validated outputs as individual CLI calls finish.

    Args:
        context: Trusted output directory for this verification run.
        answers: Completed records and question-local errors, including partial runs.
    """
    temporary = context.output_dir / "generation.pending.json"
    temporary.write_text(
        json.dumps(
            {
                "answers": [answers.records[key] for key in sorted(answers.records)],
                "errors": dict(sorted(answers.errors.items())),
                "unassigned_records": answers.unassigned_records,
                "api_failures": dict(answers.api_failures),
                "attempts": dict(answers.attempts),
            },
            indent=2,
        )
        + "\n"
    )
    temporary.replace(context.output_dir / "generation.json")


def generate_answers(
    context: VerificationContext, on_answer: AnswerCallback | None = None
) -> AccuracyAnswers:
    """Generate bounded CLI calls and publish each result in completion order.

    Args:
        context: Trusted questions, application adapter, limits, and output directory.
        on_answer: Optional trusted callback receiving the original index and its
            validated output immediately, without waiting for earlier questions.

    Returns:
        Merged records and failures in question order. One failed process cannot
        erase other answers or submit an answer on another question's behalf.
    """
    records: dict[int, dict[str, Any]] = {}
    errors: dict[int, str] = {}
    api_failures: dict[int, str] = {}
    attempts: dict[int, int] = {}
    unassigned = 0
    events = context.output_dir / "generation-events.jsonl"
    events.write_text("")

    def invoke(index: int, question: str) -> tuple[AccuracyAnswers, float]:
        """Measure one running question, excluding executor queue wait.

        Args:
            index: Trusted CLI question index.
            question: Question text without reference data.

        Returns:
            Validated outcome and elapsed seconds across its bounded attempts.
        """
        started = time.monotonic()
        answer = generate_question(context.app, context.generation, index, question)
        return answer, time.monotonic() - started

    with ThreadPoolExecutor(max_workers=context.generation.concurrency) as pool:
        futures = {
            pool.submit(invoke, index, case.question): index
            for index, case in enumerate(context.cases)
        }
        for future in as_completed(futures):
            answers, elapsed = future.result()
            records.update(answers.records)
            errors.update(answers.errors)
            api_failures.update(answers.api_failures)
            attempts.update(answers.attempts)
            unassigned += answers.unassigned_records
            with events.open("a") as stream:
                stream.write(
                    json.dumps(
                        {
                            "cli_question_id": futures[future],
                            "status": "returned",
                            "time": time.time(),
                            "elapsed_sec": elapsed,
                        }
                    )
                    + "\n"
                )
            save_generation(
                context,
                AccuracyAnswers(records, errors, unassigned, api_failures, attempts),
            )
            if on_answer is not None:
                on_answer(futures[future], answers)
    return AccuracyAnswers(
        dict(sorted(records.items())),
        dict(sorted(errors.items())),
        unassigned,
        dict(sorted(api_failures.items())),
        dict(sorted(attempts.items())),
    )
