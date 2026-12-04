"""Run no-op and oracle submissions through the complete production verifier."""

from __future__ import annotations

import json
import tomllib
from pathlib import Path
from typing import Any, Literal

import pytest
from oracle_support import exercise_development, install_oracle, model_service
from task_paths import TASK_ROOT
from test_verifier import ExactJudge
from verifier.application.client import ApplicationClient
from verifier.config import (
    load_generation_config,
    load_ingestion_timeout,
    load_scoring_config,
)
from verifier.contracts import (
    HeldOutCase,
    SourceDocument,
    VerificationContext,
)
from verifier.registry import CHECKS
from verifier.runner import verify


class BaselineJudge(ExactJudge):
    """Control whether otherwise correct fixture answers receive quality credit."""

    def __init__(self, accept_answers: bool) -> None:
        """Set the controlled outcome and initialize call diagnostics.

        Args:
            accept_answers: Whether matching answers are accepted by this fixture.
        """
        self.accept_answers = accept_answers
        self.answer_calls: list[str] = []

    def evaluate(self, case: HeldOutCase, answer: dict[str, Any]) -> dict[str, Any]:
        """Record the CLI answer and return native fixture metrics.

        Args:
            case: Synthetic question with a known reference.
            answer: CLI-produced answer record.

        Returns:
            Native Onyx metric keys with controlled correctness/completeness.
        """
        self.answer_calls.append(case.question_id)
        return super().evaluate(case, answer if self.accept_answers else {})


@pytest.mark.parametrize(
    "baseline,accept_answers,expected_reward",
    [
        ("nop", False, 0.0),
        ("oracle", True, 0.0),
        ("oracle", False, 0.0),
    ],
)
def test_baselines_use_standard_verifier(
    tmp_path: Path,
    baseline: Literal["nop", "oracle"],
    accept_answers: bool,
    expected_reward: float,
    chroma_endpoint: dict[str, str],
) -> None:
    """Verify both baselines without replacing checks, execution, or aggregation.

    Each parametrized run gets a fresh workspace and synthetic private corpus.
    The no-op leaves the workspace empty, matching Harbor's built-in nop agent.
    The oracle uses its real installer, CLI, Chroma, and retrieval implementation;
    only model services and semantic ratings are controlled. Hash embeddings do
    not solve the reviewed semantic queries, so those contract failures must
    gate reward even when the controlled answer judge grants full credit. This is a local
    integration test, not fresh-container validation or a live Onyx score.

    Args:
        tmp_path: Independent application, input, and diagnostics directory.
        baseline: Submission to prepare before invoking the production verifier.
        accept_answers: Whether the controlled judge accepts correct fixture text.
        expected_reward: Expected total from the unchanged production aggregator.
        chroma_endpoint: Fresh HTTP database shared by this trial's commands.
    """
    settings = tomllib.loads((TASK_ROOT / "task.toml").read_text())["verifier"]["env"]
    documents: list[SourceDocument] = [
        {
            "doc_id": "cedar",
            "source_type": "document",
            "title": "Cedar release",
            "content": "The Cedar release owner is Ada Chen.",
        },
        {
            "doc_id": "birch",
            "source_type": "document",
            "title": "Birch release",
            "content": "The Birch release owner is Ben Ortiz.",
        },
    ]
    corpus = tmp_path / "private-corpus.json"
    corpus.write_text(json.dumps(documents))
    cases = tuple(
        HeldOutCase(
            str(index),
            f"Who owns {document['title']}?",
            document["content"],
            (document,),
        )
        for index, document in enumerate(documents)
    )
    logs = tmp_path / "logs"
    logs.mkdir()
    app_root = tmp_path / "app"
    judge = BaselineJudge(accept_answers)
    with model_service() as server:
        if baseline == "oracle":
            app = install_oracle(app_root, server).app
            exercise_development(app)
        else:
            app_root.mkdir()
            app = ApplicationClient(app_root)
        context = VerificationContext(
            app,
            corpus,
            cases,
            judge,
            logs,
            load_scoring_config(settings),
            load_generation_config(settings),
            load_ingestion_timeout(settings),
        )

        result = verify(context)

    assert [check.requirement for check in result.checks] == [
        check.name for check in CHECKS
    ]
    assert result.metrics["reward"] == pytest.approx(expected_reward)
    if baseline == "nop":
        assert not result.passed
        assert not judge.answer_calls
        assert not server.requests
    else:
        failed = {
            check.requirement for check in result.checks if check.status != "passed"
        }
        assert "retrieval_embed_behavior" in failed
        assert failed <= {"retrieval_embed_behavior", "retrieval_hybrid_behavior"}
        assert not result.passed
        assert result.metrics["raw_onyx_reward"] == float(accept_answers)
        assert len(judge.answer_calls) == len(cases)
