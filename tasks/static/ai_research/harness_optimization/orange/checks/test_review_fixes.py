"""Regressions for required deliverables and concurrent runtime observations."""

from __future__ import annotations

import json
import shutil
from io import StringIO
from pathlib import Path

import pytest
from task_paths import TASK_ROOT
from verifier.application.client import ApplicationClient
from verifier.application.development import development_versions, json_values
from verifier.checks import test_deliverables as deliverables
from verifier.contracts import CandidateFailure, VerificationContext


@pytest.mark.parametrize(
    "filename", ["corpus.json", "questions.json", "answers.json", "report.md"]
)
def test_missing_development_deliverable_fails(
    context: VerificationContext, filename: str
) -> None:
    """Reject an otherwise complete version when a required artifact is removed.

    Args:
        context: Working submission with a complete v1 development dataset.
        filename: Artifact to remove while leaving the other roles available.
    """
    (context.app.root / "dev/v1" / filename).unlink()
    with pytest.raises(CandidateFailure):
        deliverables.test_development_artifacts(context)


def test_extra_files_and_incomplete_versions_do_not_matter(
    context: VerificationContext,
) -> None:
    """Pass on one complete version whatever else is saved beside it.

    Args:
        context: Submission with one complete version to copy and break.
    """
    root = context.app.root / "dev"
    (root / "notes.md").write_text("Compared generated answers to references.")
    (root / "v1/scratch.jsonl").write_text('{"a": 1}\n{"a": 2}\n')
    shutil.copytree(root / "v1", root / "v2")
    (root / "v2/answers.json").unlink()
    assert deliverables.test_development_artifacts(context).status == "passed"


@pytest.mark.parametrize(
    ("filename", "content"),
    [
        ("corpus.json", [{"doc_id": "d", "title": "t", "content": "c"}]),
        (
            "corpus.json",
            {"doc_id": "d", "source_type": "s", "title": "t", "content": "c"},
        ),
        ("corpus.json", []),
        ("questions.json", [{"question_id": 0, "question": "Q?", "gold_answer": "A"}]),
        (
            "questions.json",
            [{"question_id": "0", "question": "Q?", "reference_answer": "A"}],
        ),
        (
            "questions.json",
            [{"question_id": 0, "question": "Q?", "reference_answer": " "}],
        ),
        ("answers.json", [{"question_id": 0, "question": "Q?", "answer": "A"}]),
        (
            "answers.json",
            [
                {
                    "question_id": 0,
                    "question": "Q?",
                    "answer": "A",
                    "citations": [{"doc_id": "d"}],
                }
            ],
        ),
        ("report.md", " \n"),
    ],
)
def test_development_files_need_the_published_format(
    context: VerificationContext, filename: str, content: object
) -> None:
    """Reject a file whose name is right but whose records lack the published keys.

    Args:
        context: Working submission with a complete v1 development dataset.
        filename: Published file to overwrite.
        content: Replacement missing a key, using a wrong type, or empty.
    """
    path = context.app.root / "dev/v1" / filename
    path.write_text(content if isinstance(content, str) else json.dumps(content))
    with pytest.raises(CandidateFailure, match=filename):
        deliverables.test_development_artifacts(context)


def test_renamed_development_files_fail(context: VerificationContext) -> None:
    """Require the published file names; content alone does not identify a file.

    Args:
        context: Complete fixture whose question file is renamed.
    """
    version = context.app.root / "dev/v1"
    (version / "questions.json").rename(version / "cases.json")
    with pytest.raises(CandidateFailure, match="questions.json"):
        deliverables.test_development_artifacts(context)


def test_corpus_outside_the_version_folder_fails(context: VerificationContext) -> None:
    """Require the corpus beside the test data it belongs to.

    Args:
        context: Complete fixture whose corpus is moved up into dev.
    """
    root = context.app.root / "dev"
    (root / "v1/corpus.json").rename(root / "corpus.json")
    with pytest.raises(CandidateFailure, match="corpus.json"):
        deliverables.test_development_artifacts(context)


def test_unversioned_development_data_fails(context: VerificationContext) -> None:
    """Require the version folder requested by the public instruction.

    Args:
        context: Complete fixture flattened directly into dev.
    """
    version = context.app.root / "dev/v1"
    for path in version.iterdir():
        path.rename(version.parent / path.name)
    version.rmdir()
    with pytest.raises(CandidateFailure, match="its own folder"):
        deliverables.test_development_artifacts(context)


def test_escaping_development_symlinks_supply_no_artifacts(tmp_path: Path) -> None:
    """Do not read development files outside the submitted workspace.

    Args:
        tmp_path: Isolated workspace and an out-of-workspace target.
    """
    root = tmp_path / "app"
    (root / "dev/v1").mkdir(parents=True)
    outside = tmp_path / "outside.md"
    outside.write_text("Not submitted.")
    (root / "dev/v1/report.md").symlink_to(outside)
    problems = development_versions(root)["v1"]
    assert any("report.md" in problem for problem in problems)


def test_streamed_development_corpus_crosses_read_blocks() -> None:
    """Read a corpus larger than one block without truncating document bodies."""
    rows = [{"content": "x" * 70000}, {"content": "second"}]
    assert list(json_values(StringIO(json.dumps(rows)))) == rows


@pytest.mark.parametrize(
    "raw", ['[{"x":1},]', '[{"x":1}', '[{"x":1}] trailing', '{"x":']
)
def test_malformed_development_json_is_rejected(raw: str) -> None:
    """Reject incomplete artifacts rather than inferring presence from a prefix.

    Args:
        raw: A malformed saved artifact, including trailing or missing delimiters.
    """
    with pytest.raises(ValueError):
        list(json_values(StringIO(raw)))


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
