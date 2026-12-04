"""Start judging each validated CLI answer while remaining questions generate."""

from __future__ import annotations

import asyncio
from typing import Any

from verifier.application.generation import generate_answers
from verifier.checks.accuracy_inputs import AccuracyAnswers
from verifier.contracts import VerificationContext
from verifier.onyx.grading import QuestionGrader


async def generate_and_grade(
    context: VerificationContext,
) -> tuple[AccuracyAnswers, list[dict[str, Any]]]:
    """Overlap bounded generation and judging while retaining complete diagnostics.

    Args:
        context: Already ingested application, trusted questions, judge, and limits.

    Returns:
        Ordered CLI records and judgments for all nonexcluded private questions.
        Exhausted confirmed API failures are recorded in the protected checkpoints.

    Raises:
        EvaluationError: A non-API evaluation error or an unaccounted question.
            Completed outputs remain on disk. Too few scored questions is
            raised later, when the results are aggregated.
    """
    loop = asyncio.get_running_loop()
    ready: asyncio.Queue[tuple[int, AccuracyAnswers] | None] = asyncio.Queue()
    grader = QuestionGrader(context)
    judging: list[asyncio.Task[None]] = []

    def returned(index: int, answers: AccuracyAnswers) -> None:
        """Transfer one validated result from the CLI collector into the event loop.

        Args:
            index: Original question index, independent of completion order.
            answers: That question's valid record or isolated candidate failure.
        """
        loop.call_soon_threadsafe(ready.put_nowait, (index, answers))

    async def produce() -> AccuracyAnswers:
        """Run CLI collection separately and signal completion even after an error.

        Returns:
            All validated generation outcomes in original question order.
        """
        try:
            return await asyncio.to_thread(generate_answers, context, returned)
        finally:
            await ready.put(None)

    generation = asyncio.create_task(produce())
    try:
        while (item := await ready.get()) is not None:
            index, answers = item
            judging.append(asyncio.create_task(grader.evaluate(index, answers)))
        answers = await generation
        await asyncio.gather(*judging)
        return answers, grader.results()
    finally:
        await asyncio.gather(generation, *judging, return_exceptions=True)
        await grader.close()
