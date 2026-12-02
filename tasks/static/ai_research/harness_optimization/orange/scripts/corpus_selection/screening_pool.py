"""Keep screening workers occupied while emitting decisions in fixed rank order."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Iterator

from pydantic_ai.exceptions import UnexpectedModelBehavior

from corpus_selection.models import DocumentAssessment
from corpus_selection.screening import Candidate, Screener


async def ordered_screens(
    screener: Screener, batches: Iterator[tuple[Candidate, ...]]
) -> AsyncIterator[
    tuple[tuple[Candidate, ...], list[DocumentAssessment] | UnexpectedModelBehavior]
]:
    """Refill available workers without letting completion order choose documents.

    Called by select_negatives with batches in semantic rank order. A bounded
    buffer permits later requests to finish while an earlier request is slow.
    Callers must close this generator when they reach their selection quota.

    Args:
        screener: Model/cache adapter and explicit worker and prefetch limits.
        batches: Unique, prechecked document batches in deterministic order.

    Yields:
        Each original batch with validated decisions or its output-validation
        failure, strictly in input order. Provider errors propagate normally.

    Raises:
        Exception: An underlying provider or cache operation fails. Pending
            requests are cancelled; already cached decisions remain reusable.
    """
    pending: dict[asyncio.Task[list[DocumentAssessment]], int] = {}
    queued: dict[int, tuple[Candidate, ...]] = {}
    completed: dict[int, asyncio.Task[list[DocumentAssessment]]] = {}
    submitted = emitted = 0
    exhausted = False
    try:
        while not exhausted or pending or completed:
            while emitted in completed:
                task = completed.pop(emitted)
                batch = queued.pop(emitted)
                emitted += 1
                try:
                    result = task.result()
                except UnexpectedModelBehavior as error:
                    yield batch, error
                else:
                    yield batch, result
            while (
                not exhausted
                and len(pending) < screener.policy.screen_concurrency
                and len(queued) < screener.policy.screen_pending_batches
            ):
                batch = next(batches, None)
                if batch is None:
                    exhausted = True
                    break
                queued[submitted] = batch
                pending[asyncio.create_task(screener.screen(batch))] = submitted
                submitted += 1
            if pending:
                done, _ = await asyncio.wait(
                    pending, return_when=asyncio.FIRST_COMPLETED
                )
                for task in done:
                    completed[pending.pop(task)] = task
            elif not exhausted:
                continue
    finally:
        tasks = [*pending, *completed.values()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
