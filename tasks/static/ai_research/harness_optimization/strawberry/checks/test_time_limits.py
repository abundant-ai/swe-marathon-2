"""Hard time limits on memory calls, enforced by the trusted parent process."""

from __future__ import annotations

import dataclasses
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import strawberry_sdk
from sessions import worker as worker_module
from sessions.visits import CandidateFailure, MemoryTimeout, ProviderTimeout
from sessions.worker import Worker
from strawberry_sdk import Limits, Message, ObservationBatch, RecallRequest

ROOT = Path(__file__).resolve().parents[1]
STAMP = datetime(2026, 1, 5, 10, 0, tzinfo=UTC)
SHORT = Limits(recall_seconds=1, observe_seconds=2)


def store(tmp_path: Path, recall: str, observe: str = "return None") -> Path:
    """Write a one-file submission whose two methods run the supplied statements.

    Args:
        tmp_path: Receives the package and its state directory.
        recall: Python statements for the body of recall.
        observe: Python statements for the body of observe.
    Returns:
        Directory to pass to the worker as the application root.
    """
    package = tmp_path / "app" / "strawberry"
    package.mkdir(parents=True)
    (tmp_path / "state").mkdir()
    body = "\n".join(
        [
            "import time",
            "import strawberry_sdk as sdk",
            "from strawberry_sdk import MemoryContext",
            "class MemoryStore:",
            "    def __init__(self, state_dir): pass",
            "    def observe(self, batch):",
            *(f"        {line}" for line in observe.splitlines()),
            "    def recall(self, request):",
            *(f"        {line}" for line in recall.splitlines()),
        ]
    )
    (package / "memory.py").write_text(body + "\n")
    return tmp_path / "app"


def launch(
    application: Path, complete: Callable[[str], str] = lambda prompt: "ok"
) -> Worker:
    """Start the real worker protocol with this checkout's SDK and no jail."""
    return Worker(
        [sys.executable, str(ROOT / "common/worker_main.py")],
        str(application),
        str(application.parent / "state"),
        complete,
        environment={"PYTHONPATH": str(ROOT / "common")},
    )


def request() -> RecallRequest:
    """Build a minimal valid recall request."""
    return RecallRequest(
        user_id="u",
        session_id="s",
        timestamp=STAMP,
        query="What changed?",
        messages=[Message(role="user", content="What changed?", timestamp=STAMP)],
        token_budget=4096,
    )


def batch() -> ObservationBatch:
    """Build a minimal valid observation batch."""
    return ObservationBatch(
        user_id="u",
        session_id="s",
        batch_id="s",
        timestamp=STAMP,
        messages=[Message(role="user", content="Hello", timestamp=STAMP)],
    )


def test_limits_are_published_read_only_and_are_the_enforced_values() -> None:
    """Enforce the same object the SDK shows, and refuse reassignment."""
    assert worker_module.LIMITS is strawberry_sdk.LIMITS
    assert dataclasses.asdict(strawberry_sdk.LIMITS) == {
        "recall_seconds": 300,
        "observe_seconds": 300,
        "memory_bytes": 24 * 1024**3,
    }
    # The shared pool applies the published memory figure, and the brief states it.
    assert worker_module.POOL.limit == strawberry_sdk.LIMITS.memory_bytes
    assert "24 GB of memory in total" in (ROOT / "instruction.md").read_text()
    assert "RLIMIT" not in (ROOT / "tests/verifier/launch_worker.c").read_text()
    with pytest.raises(dataclasses.FrozenInstanceError):
        strawberry_sdk.LIMITS.recall_seconds = 9999  # type: ignore[misc]
    with pytest.raises((AttributeError, TypeError)):
        strawberry_sdk.LIMITS.extra = 1  # type: ignore[attr-defined]
    assert strawberry_sdk.MEMORY_MODEL == "gpt-6.1-terra"
    assert strawberry_sdk.MEMORY_REASONING == "medium"
    brief = (ROOT / "instruction.md").read_text()
    assert "300 seconds" in brief
    # The brief states the limits and leaves out how a run is scored.
    assert "fails that visit" not in brief and "LIMITS" not in brief
    # A timeout costs its visit like any other submission failure.
    assert issubclass(MemoryTimeout, CandidateFailure)
    assert not issubclass(ProviderTimeout, CandidateFailure)


@pytest.mark.parametrize(("operation", "limit"), [("recall", 1), ("observe", 2)])
def test_sleeping_store_is_killed_at_its_own_limit(
    operation: str, limit: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """End a sleeping call at its limit and report a timeout, not a crash.

    Args:
        operation: Memory method under test.
        limit: Shortened limit for that method, in seconds.
        tmp_path: Holds the sleeping submission.
        monkeypatch: Shorten the limits in the trusted parent only.
    """
    monkeypatch.setattr(worker_module, "LIMITS", SHORT)
    application = store(
        tmp_path,
        recall="time.sleep(30)\nreturn MemoryContext(text='late')",
        observe="time.sleep(30)",
    )
    worker = launch(application)
    start = time.monotonic()
    with pytest.raises(MemoryTimeout, match=f"{operation} exceeded its {limit}-second"):
        worker.recall(request()) if operation == "recall" else worker.observe(batch())
    assert limit <= time.monotonic() - start < limit + 2


def test_store_cannot_extend_its_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ignore a submission that rewrites the limits it can see."""
    monkeypatch.setattr(worker_module, "LIMITS", SHORT)
    application = store(
        tmp_path,
        recall=(
            "sdk.LIMITS = sdk.Limits(recall_seconds=9999)\n"
            "time.sleep(30)\nreturn MemoryContext(text='late')"
        ),
    )
    start = time.monotonic()
    with pytest.raises(MemoryTimeout):
        launch(application).recall(request())
    assert time.monotonic() - start < 3


def test_model_request_is_bounded_only_by_the_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Let a slow request use the call's time, and end the call at its own limit."""
    monkeypatch.setattr(
        worker_module, "LIMITS", Limits(recall_seconds=4, observe_seconds=4)
    )
    application = store(
        tmp_path, recall="return MemoryContext(text=sdk.complete('summarize'))"
    )
    calls: list[int] = []

    def slow(prompt: str) -> str:
        """Answer after three seconds, well past any per-request cap there used to be."""
        calls.append(1)
        time.sleep(3)
        return "summary"

    assert launch(application, slow).recall(request()).text == "summary"
    assert len(calls) == 1

    def stalled(prompt: str) -> str:
        """Stand in for a provider that answers after the call has ended."""
        time.sleep(8)
        return "late"

    start = time.monotonic()
    with pytest.raises(MemoryTimeout, match="recall exceeded its 4-second"):
        launch(application, stalled).recall(request())
    assert 4 <= time.monotonic() - start < 6


def test_model_requests_are_not_limited_in_number(tmp_path: Path) -> None:
    """Answer every request a call makes, and refuse only a prompt that is too long."""
    application = store(
        tmp_path,
        recall=(
            "parts = [sdk.complete(f'part {i}') for i in range(12)]\n"
            "try:\n"
            "    sdk.complete('word ' * 20000)\n"
            "except RuntimeError as error:\n"
            "    parts.append(str(error))\n"
            "return MemoryContext(text=' | '.join(parts))"
        ),
    )
    prompts: list[str] = []

    def answer(prompt: str) -> str:
        """Record each relayed prompt and answer at once."""
        prompts.append(prompt)
        return "ok"

    text = launch(application, answer).recall(request()).text
    assert prompts == [f"part {i}" for i in range(12)]
    parts = text.split(" | ")
    assert parts[:12] == ["ok"] * 12 and "at most 16,384 tokens" in parts[12]
    assert "MEMORY_CALLS" not in (ROOT / "task.toml").read_text()


def test_failure_keeps_exit_status_and_last_error_output(tmp_path: Path) -> None:
    """Explain a crashed call with its exit status and the tail of its error output."""
    from sessions.worker import ERROR_TAIL_BYTES

    crash = store(
        tmp_path / "crash",
        recall="import sys\nprint('x' * 50000, file=sys.stderr)\nraise ValueError('index file is corrupt')",
    )
    with pytest.raises(CandidateFailure) as caught:
        launch(crash).recall(request())
    message = str(caught.value)
    assert "Memory process exited with code 1" in message
    assert "ValueError: index file is corrupt" in message
    assert len(message.encode()) < ERROR_TAIL_BYTES + 400

    quiet = store(tmp_path / "quiet", recall="import os\nos._exit(3)")
    with pytest.raises(
        CandidateFailure, match="exited with code 3. Last error output: none"
    ):
        launch(quiet).recall(request())


def test_fast_store_and_a_crash_keep_their_meaning(tmp_path: Path) -> None:
    """Return a prompt answer normally and keep a crash as a per-visit failure."""
    good = store(tmp_path / "good", recall="return MemoryContext(text='remembered')")
    assert launch(good).recall(request()).text == "remembered"
    bad = store(tmp_path / "bad", recall="raise ValueError('broken')")
    with pytest.raises(CandidateFailure):
        launch(bad).recall(request())


def test_submission_failure_costs_one_visit_and_carries_state_forward(
    tmp_path: Path,
) -> None:
    """Commit a failed visit with the previous memory and applications, then grade it zero."""
    from verifier import grading
    from verifier.run import commit_failed

    prior, stage, dest = tmp_path / "s001", tmp_path / ".pending", tmp_path / "s002"
    (prior / "memory").mkdir(parents=True)
    (prior / "memory" / "notes.txt").write_text("kept")
    (prior / "world.sqlite").write_bytes(b"world")
    stage.mkdir()
    (stage / "transcript.jsonl").write_text("partial\n")
    (stage / "memory").mkdir()
    (stage / "memory" / "notes.txt").write_text("half-written")

    commit_failed(
        stage, prior, dest, "recall exceeded its 300-second limit", "submission"
    )
    assert (dest / "memory" / "notes.txt").read_text() == "kept"
    assert (dest / "world.sqlite").read_bytes() == b"world"
    assert (dest / "transcript.jsonl").read_text() == "partial\n"
    row = grading.grade(dest, tmp_path / "unused", {"family": "tool", "eligible": True})
    assert row["score"] == 0 and row["failure"]["cause"] == "submission"


def test_provider_timeout_ends_the_run_and_is_never_retried_as_a_visit() -> None:
    """Pass a provider timeout straight through and record it as the reason to stop."""
    from verifier.run import Halt, retry

    attempts: list[int] = []

    def provider_down() -> Any:
        """Fail the way a request unanswered on every attempt fails."""
        attempts.append(1)
        raise ProviderTimeout("Model request was not answered on 4 attempts")

    with pytest.raises(ProviderTimeout):
        retry(provider_down, 3)
    assert len(attempts) == 1

    own: list[int] = []

    def too_slow() -> Any:
        """Fail the way a memory call past its limit fails."""
        own.append(1)
        raise MemoryTimeout("recall exceeded its 300-second limit")

    with pytest.raises(MemoryTimeout):
        retry(too_slow, 3)
    assert len(own) == 1

    halt = Halt()
    assert not halt.is_set() and halt.error is None
    first, second = ProviderTimeout("first"), RuntimeError("second")
    halt.set(first)
    halt.set(second)
    assert halt.is_set() and halt.error is first


def test_assistant_and_judge_timeouts_become_provider_timeouts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Report a request that timed out on every attempt as the provider's failure."""
    import httpx
    from openai import APITimeoutError
    from sessions.assistant import Terra
    from verifier import judging

    timeout = APITimeoutError(request=httpx.Request("POST", "https://example.test"))
    monkeypatch.setenv("STRAWBERRY_TERRA_KEY", "test-key")
    monkeypatch.delenv("STRAWBERRY_PUBLIC_GATEWAY", raising=False)
    terra = Terra(tmp_path / "usage.jsonl")

    def unanswered(**request: object) -> Any:
        """Fail as the client does once its own retries are used up."""
        raise timeout

    monkeypatch.setattr(terra.client.responses, "create", unanswered)
    with pytest.raises(ProviderTimeout, match="Assistant request .* 4 attempts"):
        terra.response([{"role": "user", "content": "Hi"}], "role", [], "assistant")

    class TimedOutAgent:
        """Stand in for a judge whose request never returns."""

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            """Accept the production constructor arguments."""

        def output_validator(self, function: Any) -> Any:
            """Accept the production validator registration."""
            return function

        async def run(self, prompt: str, deps: tuple[str, ...]) -> Any:
            """Raise the timeout wrapped the way a framework wraps it."""
            raise RuntimeError("model request failed") from timeout

    monkeypatch.setenv("STRAWBERRY_SOL_KEY", "test-key")
    monkeypatch.setattr(judging, "Agent", TimedOutAgent)
    with pytest.raises(ProviderTimeout, match="Judge request .* 4 attempts"):
        judging.assess("recall", {"p0": "fact"}, {})
    assert not judging.timed_out(RuntimeError("other failure"))

    monkeypatch.setattr(terra.helper.responses, "create", unanswered)
    with pytest.raises(
        ProviderTimeout, match="Memory model request .* 90 seconds on 2 attempts"
    ):
        terra.complete("Summarize this visit.")


def test_complete_provider_timeout_propagates_through_worker(tmp_path: Path) -> None:
    """Propagate an exhausted complete() provider timeout without blaming the store.

    Exercises the real Worker relay when complete() raises ProviderTimeout so
    the worker stops immediately and surfaces ProviderTimeout instead of
    hanging until MemoryTimeout or misclassifying the call as CandidateFailure.

    Args:
        tmp_path: Temporary directory for the probe store and its state.
    """
    app = store(
        tmp_path,
        recall='return MemoryContext(text=sdk.complete("summarize"))',
    )

    def timed_out_complete(prompt: str) -> str:
        """Simulate a memory-helper request whose attempts all timed out."""
        raise ProviderTimeout(
            "Memory model request was not answered within 90 seconds on 2 attempts"
        )

    worker = launch(app, complete=timed_out_complete)
    with pytest.raises(ProviderTimeout, match="90 seconds on 2 attempts") as caught:
        worker.recall(request())
    assert not isinstance(caught.value, CandidateFailure)
