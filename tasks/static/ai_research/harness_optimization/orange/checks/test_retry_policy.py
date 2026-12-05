"""Exercise trusted API exclusions separately from ordinary submission failures."""

from __future__ import annotations

import asyncio
import json
import threading
import time
from contextlib import contextmanager
from dataclasses import replace
from itertools import pairwise
from pathlib import Path
from typing import Any

import pytest
from orange_broker.sessions import Session
from verifier.application import client as client_module
from verifier.application.client import ApplicationClient
from verifier.application.generation import generate_question
from verifier.application.process import CommandResult
from verifier.checks.accuracy_inputs import AccuracyAnswers
from verifier.config import GenerationConfig
from verifier.contracts import (
    CandidateFailure,
    CommandTimeout,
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


def test_broker_command_drains_late_provider_failure_after_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Wait for broker command teardown before checking session.events on failure.

    Simulates a worker thread that unwinds and records ProviderFailure only
    after Broker.command sets session.active = False.

    Args:
        tmp_path: Temporary application root.
        monkeypatch: Replaces run_process and freeze_outputs for a deterministic race.
    """
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    session = Session(uid=20001, deadline=time.monotonic() + 30, role="cli")
    started = threading.Event()

    def slow_dispatch() -> None:
        """Record a provider failure only after command teardown revokes the session."""
        with session.dispatching():
            started.set()
            while session.active:
                time.sleep(0.005)
            session.record(
                {
                    "phase": "failed",
                    "operation": "generate",
                    "kind": "provider",
                    "error": "Trusted model gateway observed upstream HTTP 502",
                }
            )

    worker = threading.Thread(target=slow_dispatch, daemon=True)

    class FakeBroker:
        """Minimal broker stand-in exercising command-exit dispatch draining."""

        socket_path = tmp_path / "service.sock"
        python = Path("/usr/bin/python3")

        @contextmanager
        def command(self, timeout: float):
            """Yield the active session, then revoke and drain in-flight dispatches."""
            try:
                yield session
            finally:
                session.active = False
                assert session.wait_for_dispatches(timeout=5.0)

    app = ApplicationClient(app_dir, broker=FakeBroker())  # type: ignore[arg-type]
    monkeypatch.setattr(app, "freeze_outputs", lambda _uid: None)

    def timed_out(*_args: object, **_kwargs: object) -> CommandResult:
        """Start the in-flight dispatch and immediately raise CommandTimeout."""
        worker.start()
        assert started.wait(timeout=2.0)
        raise CommandTimeout("Command exceeded 1200 seconds")

    monkeypatch.setattr(client_module, "run_process", timed_out)
    with pytest.raises(ProviderFailure, match="HTTP 502"):
        app.run(["orange", "answer"], timeout=1200)
    worker.join(timeout=2.0)


def test_broker_command_preserves_recovered_transient_provider_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Return a successful CLI result even if an earlier broker dispatch hit HTTP 502.

    Args:
        tmp_path: Temporary application root.
        monkeypatch: Replaces run_process and freeze_outputs.
    """
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    session = Session(uid=20002, deadline=time.monotonic() + 30, role="cli")

    class FakeBroker:
        """Minimal broker stand-in whose command records a recovered provider error."""

        socket_path = tmp_path / "service.sock"
        python = Path("/usr/bin/python3")

        @contextmanager
        def command(self, timeout: float):
            """Yield the session and close it cleanly."""
            try:
                yield session
            finally:
                session.active = False
                session.wait_for_dispatches(timeout=5.0)

    app = ApplicationClient(app_dir, broker=FakeBroker())  # type: ignore[arg-type]
    monkeypatch.setattr(app, "freeze_outputs", lambda _uid: None)

    def recovered(*_args: object, **_kwargs: object) -> CommandResult:
        """Simulate a transient provider failure followed by a successful retry."""
        session.record(
            {
                "phase": "failed",
                "operation": "generate",
                "kind": "provider",
                "error": "Trusted model gateway observed upstream HTTP 502",
            }
        )
        session.record({"phase": "completed", "operation": "generate", "value": {}})
        return CommandResult(0, "[]", "")

    monkeypatch.setattr(client_module, "run_process", recovered)
    result = app.run(["orange", "answer"], timeout=60)
    assert result.code == 0 and result.stdout == "[]"
    assert len(result.observations) == 2


@pytest.mark.parametrize(
    ("second_error", "expect_api_failure"),
    [
        (CommandTimeout("Command exceeded 1.0 seconds"), True),
        (CandidateFailure("Command exited 1: crash"), False),
    ],
)
def test_generate_question_preserves_provider_failure_on_followup_timeout(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    second_error: CandidateFailure,
    expect_api_failure: bool,
) -> None:
    """Keep confirmed provider attribution when a follow-up attempt times out.

    A genuine non-timeout candidate failure on a later attempt still clears the
    prior provider failure and scores the question as a candidate error.

    Args:
        tmp_path: Temporary application root.
        monkeypatch: Replaces the CLI invocation.
        second_error: Failure raised on the follow-up attempt.
        expect_api_failure: Whether the question should remain API-excluded.
    """
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    app = ApplicationClient(app_dir)
    calls = 0

    def cli(*_args: str, **_kwargs: Any) -> CommandResult:
        """Raise ProviderFailure first, then the follow-up error."""
        nonlocal calls
        calls += 1
        if calls == 1:
            raise ProviderFailure("Trusted model gateway observed upstream HTTP 503")
        raise second_error

    monkeypatch.setattr(app, "cli", cli)
    result = generate_question(app, GenerationConfig(1, 5, 1), 0, "Question")
    assert result.attempts == {0: 2}
    assert bool(result.api_failures) is expect_api_failure
    assert bool(result.errors) is (not expect_api_failure)
