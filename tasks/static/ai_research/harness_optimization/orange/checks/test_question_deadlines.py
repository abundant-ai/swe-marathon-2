"""Check that answer deadlines permit unlimited searches and ordinary launchers."""

from __future__ import annotations

import sys

import pytest
from verifier.application.generation import generate_answers
from verifier.checks.test_cli import test_required_call_paths as check_call_paths
from verifier.contracts import HeldOutCase, VerificationContext


@pytest.mark.parametrize("parallel", [False, True])
def test_searches_over_fifty_are_accepted(
    context: VerificationContext, parallel: bool
) -> None:
    """Accept one hundred retrievals when the answer finishes before its deadline.

    Args:
        context: Local CLI fixture without live model calls.
        parallel: Whether retrieval coroutines run concurrently or sequentially.
    """
    source = context.app.root / "main.py"
    source.write_text(
        source.read_text()
        + f'''

import asyncio

async def retrieve(query: str, retrieval_method: RetrievalMethod) -> RetrievedItem:
    """Record a controlled search and yield to other retrievals."""
    with (Path(__file__).parent / "executed.txt").open("a") as stream:
        stream.write(query + "\\n")
    await asyncio.sleep(0)
    return RetrievedItem(passages=[])

async def generate(query: str) -> GeneratedAnswer:
    """Run one hundred searches before returning a controlled answer."""
    if {parallel!r}:
        await asyncio.gather(*(retrieve(query, "hybrid") for _ in range(100)))
    else:
        for _ in range(100):
            await retrieve(query, "bm25")
    return GeneratedAnswer(answer="finished", citations=[])
'''
    )
    context.cases = (HeldOutCase("first", "first", "finished"),)
    answers = generate_answers(context)
    assert not answers.errors
    assert answers.records[0]["answer"] == "finished"
    assert (context.app.root / "executed.txt").read_text().splitlines() == [
        "first"
    ] * 100


def test_accuracy_accepts_isolated_python_launcher(
    context: VerificationContext,
) -> None:
    """Accept a CLI that intentionally does not load Python startup hooks.

    Args:
        context: Fixture with a compliant CLI and a replaceable executable.
    """
    launcher = context.app.root / "orange"
    launcher.write_text(
        f"#!{sys.executable} -I\n"
        "import runpy, sys\n"
        "from pathlib import Path\n"
        "sys.path.insert(0, str(Path(__file__).parent))\n"
        "runpy.run_path(str(Path(__file__).parent / 'cli.py'), run_name='__main__')\n"
    )
    context.app.cli("ingest", "--path", str(context.corpus_path), "--refresh")
    answers = generate_answers(context)
    assert not answers.errors
    assert len(answers.records) == len(context.cases)
    check_call_paths(context)
