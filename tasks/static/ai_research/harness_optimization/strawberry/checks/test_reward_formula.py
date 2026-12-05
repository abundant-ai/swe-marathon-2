"""Reward = interface x accuracy."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from sessions.errors import CandidateFailure, MemoryTimeout
from test_time_limits import launch

ROOT = Path(__file__).resolve().parents[1]

# Saves each batch once under the state directory and honours the allowance.
# It counts words, at most half the allowance, to stay clear of the token limit
# without loading the tokenizer inside the test process.
GOOD = """
import json
from pathlib import Path
from strawberry_sdk import MemoryContext

class MemoryStore:
    def __init__(self, state_dir):
        self.state = Path(state_dir)
    def observe(self, batch):
        path = self.state / (batch.user_id + "-" + batch.batch_id + ".json")
        path.write_text(json.dumps([m.content for m in batch.messages]))
    def recall(self, request):
        words = []
        for path in sorted(self.state.glob(request.user_id + "-*.json")):
            words += " ".join(json.loads(path.read_text())).split()
        words = (words * REPEAT)[: LIMIT // 2]
        return MemoryContext(text=" ".join(words))
"""


def submission(tmp_path: Path, source: str) -> Path:
    """Write a one-file store and return the application root for the worker.

    Args:
        tmp_path: Receives the package and its state directory.
        source: Whole text of memory.py.
    """
    package = tmp_path / "app" / "strawberry"
    package.mkdir(parents=True)
    (tmp_path / "state").mkdir()
    (package / "memory.py").write_text(source)
    return tmp_path / "app"


def test_final_reward_gates_on_interface() -> None:
    """A broken interface is 0; a passing interface returns accuracy unchanged."""
    from verifier.reward_rule import final_reward

    accuracy = 59 / 96
    assert final_reward(accuracy, True) == accuracy
    assert final_reward(accuracy, False) == 0.0
    assert final_reward(0.0, True) == 0.0
    with pytest.raises(ValueError, match="out of range"):
        final_reward(1.2, True)


def test_contract_passes_a_store_that_follows_the_brief(tmp_path: Path) -> None:
    """Save a visit, accept it again, and answer within both allowances.

    Args:
        tmp_path: Holds the submission and its state.
    """
    from verifier.contract import STEPS, contract_check

    source = GOOD.replace("REPEAT", "400").replace("LIMIT", "request.token_budget")
    result = contract_check(launch(submission(tmp_path, source)))
    assert result["passed"] is True
    assert [s["step"] for s in result["steps"]] == list(STEPS)
    assert {s["outcome"] for s in result["steps"]} == {"passed"}
    # Two users were observed; the first user's repeated batch left one copy.
    assert len(list((tmp_path / "state").glob("*.json"))) == 2


@pytest.mark.parametrize(
    ("source", "step"),
    [
        # Ignores the requested allowance and always fills 4,096 tokens.
        (
            GOOD.replace("REPEAT", "400").replace("LIMIT", "4096"),
            "recall_small_allowance",
        ),
        # Refuses a batch it has already seen.
        (
            GOOD.replace("REPEAT", "1")
            .replace("LIMIT", "request.token_budget")
            .replace(
                "        path.write_text",
                "        assert not path.exists()\n        path.write_text",
            ),
            "observe_same_batch_again",
        ),
        # Returns plain text where a MemoryContext is required.
        (
            GOOD.replace('return MemoryContext(text=" ".join(words))', "return 'x'")
            .replace("REPEAT", "1")
            .replace("LIMIT", "request.token_budget"),
            "recall",
        ),
        # Mixes different people's memories inside one shared state directory.
        (
            GOOD.replace("REPEAT", "1")
            .replace("LIMIT", "request.token_budget")
            .replace('request.user_id + "-*.json"', '"*.json"'),
            "recall_other_user_isolated",
        ),
        # Cannot be loaded at all.
        ("class Other: pass\n", "observe"),
    ],
)
def test_contract_fails_a_store_that_breaks_the_brief(
    source: str, step: str, tmp_path: Path
) -> None:
    """Fail at the first broken rule and run nothing after it.

    Args:
        source: A store with one contract violation.
        step: The step where the violation shows.
        tmp_path: Holds the submission and its state.
    """
    from verifier.contract import contract_check

    result = contract_check(launch(submission(tmp_path, source)))
    assert result["passed"] is False
    outcomes = {s["step"]: s["outcome"] for s in result["steps"]}
    assert outcomes[step] == "failed"
    after = list(outcomes)[list(outcomes).index(step) + 1 :]
    assert all(outcomes[name] == "not_run" for name in after)


def test_slow_call_does_not_fail_the_contract() -> None:
    """Record a call that ran past its limit and leave the verdict to the visits."""
    from strawberry_sdk import MemoryContext
    from verifier.contract import contract_check

    class Slow:
        """Stand-in store whose first observe times out."""

        calls = 0

        def observe(self, batch: object) -> None:
            """Time out once, then accept."""
            self.calls += 1
            if self.calls == 1:
                raise MemoryTimeout("observe exceeded its 300-second limit")

        def recall(self, request: object) -> MemoryContext:
            """Return a valid, empty context."""
            return MemoryContext(text="")

    result = contract_check(Slow())
    assert result["passed"] is True
    assert [s["outcome"] for s in result["steps"]] == [
        "timed_out",
        "passed",
        "passed",
        "passed",
        "passed",
        "passed",
    ]


def run_verify(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    interface: bool,
) -> tuple[dict, dict, list[int]]:
    """Run verify() with one passed visit per user and a set contract verdict.

    Args:
        tmp_path: Stand-in for the verifier's output, jail and package paths.
        monkeypatch: Replaces the session run and the sandbox; no model call.
        interface: Verdict the contract check returns.
    Returns:
        The report, the published reward file, and how often the panel ran.
    """
    import verify

    panel = json.loads((ROOT / "tests/private/panel.json").read_text())
    rows = [
        {
            "user": p["name"],
            "visit": v["key"],
            "family": v["family"],
            "score": (1 if i == 5 else 0) if v["eligible"] else None,
            "strict": 0,
        }
        for p in panel
        for i, v in enumerate(p["visits"])
    ]
    ran: list[int] = []

    def panel_run(*args: object, **kwargs: object) -> list[dict]:
        """Count the run and return the prepared rows."""
        ran.append(1)
        return rows

    steps = [{"step": "observe", "outcome": "passed" if interface else "failed"}]
    monkeypatch.setattr(verify, "run_panel", panel_run)
    monkeypatch.setattr(verify, "configure_tracing", lambda: None)
    monkeypatch.setattr(
        verify,
        "sandbox_contract",
        lambda *a, **k: {"passed": interface, "steps": steps},
    )
    code = tmp_path / "app" / "strawberry"
    code.mkdir(parents=True)
    (code / "memory.py").write_text("class MemoryStore: pass\n")
    out = tmp_path / "logs"
    assert verify.verify(ROOT / "tests/private", out, tmp_path / "jail", code) == 0
    return (
        json.loads((out / "report.json").read_text()),
        json.loads((out / "reward.json").read_text()),
        ran,
    )


def test_published_reward_equals_accuracy_when_contract_holds(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Publish accuracy directly when the contract holds.

    Args:
        tmp_path: Stand-in for the verifier's paths.
        monkeypatch: Replaces the session run and the sandbox.
    """
    report, reward, ran = run_verify(tmp_path, monkeypatch, True)
    assert ran == [1]
    assert report["accuracy"] == 4 / 96 and report["passed"] == 4
    assert "development_record" not in report
    assert report["interface"]["passed"] is True
    assert reward == {"reward": report["reward"]}
    assert reward["reward"] == pytest.approx(4 / 96)


def test_broken_contract_scores_zero_without_running_any_visit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Publish 0 for a store that breaks the contract.

    Args:
        tmp_path: Stand-in for the verifier's paths.
        monkeypatch: Replaces the session run and the sandbox.
    """
    report, reward, ran = run_verify(tmp_path, monkeypatch, False)
    assert ran == []
    assert reward == {"reward": 0.0}
    assert report["accuracy"] == 0.0 and report["interface"]["passed"] is False
    assert report["submission_error"] == "The store does not follow the contract"


def test_candidate_failure_is_the_only_failure_the_contract_absorbs() -> None:
    """Let anything that is not the store's fault end the run."""
    from verifier.contract import contract_check

    class Outage:
        """Stand-in store whose model provider is down."""

        def observe(self, batch: object) -> None:
            """Raise what a failed provider request raises."""
            raise RuntimeError("Model request failed")

    with pytest.raises(RuntimeError, match="Model request failed"):
        contract_check(Outage())
    assert issubclass(MemoryTimeout, CandidateFailure)


def test_reference_solution_installs_memory_module() -> None:
    """Verify solve.sh installs the full reference package without dev notes."""
    script = (ROOT / "solution/solve.sh").read_text()
    package = ROOT / "solution/strawberry"
    assert (package / "memory.py").is_file()
    assert "cp /solution/strawberry/*.py /app/strawberry/" in script
    assert "solution/dev" not in script
    assert not (ROOT / "solution/dev").exists()
