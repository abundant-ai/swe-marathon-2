"""Regressions for concurrent runtime observations."""

from __future__ import annotations

from pathlib import Path

from task_paths import TASK_ROOT
from verifier.application.client import ApplicationClient


def test_parallel_worker_calls_keep_distinct_trace_identities(tmp_path: Path) -> None:
    """Observe simultaneous retrievals without losing identities or ancestry.

    Args:
        tmp_path: Application workspace for a controlled thread-based submission.
    """
    source = (
        (TASK_ROOT / "instruction.md")
        .read_text()
        .split("```python\n", 1)[1]
        .split("```", 1)[0]
    )
    source += '''
import asyncio
import threading
barrier = threading.Barrier(16)

async def retrieve(query: str, retrieval_method: RetrievalMethod) -> RetrievedItem:
    """Synchronize worker entry, then return a typed empty fixture result."""
    barrier.wait(timeout=10)
    await asyncio.sleep(0)
    return RetrievedItem(passages=[])

async def generate(query: str) -> GeneratedAnswer:
    """Run sixteen concurrent retrievals with inherited generation ancestry."""
    await asyncio.gather(*(asyncio.to_thread(asyncio.run, retrieve(str(i), "hybrid")) for i in range(16)))
    return GeneratedAnswer(answer="Done", citations=[])
'''
    (tmp_path / "main.py").write_text(source)
    observation = ApplicationClient(tmp_path).probe("generate", "parallel")
    events = [event for event in observation["events"] if event["name"] == "retrieve"]
    assert len(events) == 16
    assert {event["query"] for event in events} == {str(index) for index in range(16)}
    assert len({event["id"] for event in events}) == 16
    assert all(
        {"name": "generate", "id": "generation-1"} in event["ancestors"]
        for event in events
    )
