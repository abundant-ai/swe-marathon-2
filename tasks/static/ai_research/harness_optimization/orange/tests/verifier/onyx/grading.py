"""Bounded per-question judging with durable, ordered evaluation diagnostics."""

from __future__ import annotations

import asyncio
import json
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Literal

from verifier.checks.accuracy_inputs import AccuracyAnswers
from verifier.contracts import (
    EvaluationError,
    JudgeInputTooLarge,
    ProviderFailure,
    VerificationContext,
)


class QuestionGrader:
    """Own one run's judge workers, outcomes, and protected checkpoint files."""

    def __init__(self, context: VerificationContext) -> None:
        """Initialize a fresh grading session from trusted runtime settings.

        Args:
            context: Fixed questions, configured judge, limits, and output directory.
        """
        self.context = context
        self.semaphore = asyncio.Semaphore(context.scoring.question_concurrency)
        self.pool = ThreadPoolExecutor(max_workers=context.scoring.question_concurrency)
        self.completed: dict[int, dict[str, Any]] = {}
        self.failures: dict[int, str] = {}
        self.excluded: dict[int, str] = {}
        self.submitted: set[int] = set()
        (context.output_dir / "judging-events.jsonl").write_text("")

    def record_event(
        self, index: int, status: Literal["started", "completed", "failed"]
    ) -> None:
        """Record lifecycle timestamps without exposing private inputs to candidates.

        Args:
            index: Original CLI question index.
            status: Whether judging began, completed, or failed.
        """
        with (self.context.output_dir / "judging-events.jsonl").open("a") as stream:
            stream.write(
                json.dumps(
                    {"cli_question_id": index, "status": status, "time": time.time()}
                )
                + "\n"
            )

    def checkpoint(self) -> None:
        """Atomically preserve all completed outcomes, including infrastructure errors."""
        payload = {
            "results": [self.completed[key] for key in sorted(self.completed)],
            "errors": dict(sorted(self.failures.items())),
            "api_exclusions": dict(sorted(self.excluded.items())),
            "scored_questions": len(self.completed),
            "expected_questions": len(self.context.cases),
        }
        temporary = self.context.output_dir / "judgments.pending.json"
        temporary.write_text(json.dumps(payload, indent=2) + "\n")
        temporary.replace(self.context.output_dir / "judgments.json")

    async def evaluate(self, index: int, answers: AccuracyAnswers) -> None:
        """Judge one returned answer without waiting for unrelated CLI processes.

        Args:
            index: Trusted CLI index selecting the original private question.
            answers: Validated records and failures; an invalid answer is scored empty.

        Raises:
            EvaluationError: An internal caller submits an unknown or duplicate index.
                Model failures are checkpointed and raised by results after draining.
        """
        if index not in range(len(self.context.cases)) or index in self.submitted:
            raise EvaluationError("Unknown or duplicate question submitted for judging")
        self.submitted.add(index)
        if index in answers.api_failures:
            self.excluded[index] = answers.api_failures[index]
            self.checkpoint()
            return
        async with self.semaphore:
            answer = (
                answers.records.get(index, {}) if index not in answers.errors else {}
            )
            # Citations are not checked or limited for now: the answer is
            # scored on its text. citation_error stays in each row, always None.
            citation_error = None
            missing_answer = not bool(answer.get("answer", "").strip())
            self.record_event(index, "started")
            try:
                row = await asyncio.get_running_loop().run_in_executor(
                    self.pool,
                    self.context.judge.evaluate,
                    self.context.cases[index],
                    answer,
                )
                self.completed[index] = row | {
                    "cli_question_id": index,
                    "input_error": answers.errors.get(index) or citation_error,
                    "citation_error": citation_error,
                    "missing_answer": missing_answer,
                }
                self.record_event(index, "completed")
            except JudgeInputTooLarge as exc:
                # Too large to judge: zero for this question, like any other
                # unusable answer. An empty answer is scored without model calls.
                row = await asyncio.get_running_loop().run_in_executor(
                    self.pool,
                    self.context.judge.evaluate,
                    self.context.cases[index],
                    {},
                )
                self.completed[index] = row | {
                    "cli_question_id": index,
                    "input_error": str(exc),
                    "citation_error": None,
                    "missing_answer": missing_answer,
                }
                self.record_event(index, "completed")
            except ProviderFailure as exc:
                self.excluded[index] = str(exc)
                self.record_event(index, "failed")
            except EvaluationError as exc:
                self.failures[index] = str(exc)
                self.record_event(index, "failed")
            self.checkpoint()

    def results(self) -> list[dict[str, Any]]:
        """Return scored results after accounting for every original question.

        Returns:
            One outcome per nonexcluded question, including zeros for missing answers.
            Exhausted trusted API failures appear separately in the checkpoint.

        Raises:
            EvaluationError: A non-API evaluation error or unaccounted question prevents aggregation.
        """
        if self.failures or set(self.completed) | set(self.excluded) != set(
            range(len(self.context.cases))
        ):
            raise EvaluationError(
                f"Onyx judging incomplete or failed for {len(self.failures)} questions; see judgments.json"
            )
        return [self.completed[index] for index in sorted(self.completed)]

    async def close(self) -> None:
        """Drain judge workers without blocking the event loop used by model calls."""
        await asyncio.to_thread(self.pool.shutdown, wait=True)
