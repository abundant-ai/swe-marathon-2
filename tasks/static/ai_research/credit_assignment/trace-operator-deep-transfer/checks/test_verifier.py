"""The verifier on the oracle, a do-nothing workspace, and adversarial fixtures.

Each test runs the real export worker, the trusted job processes, and the
contract and safety checks on two small safety cases, as the current user.
Deep and tabular checks are exercised by the end-to-end run recorded in the
README, not here, because they take tens of minutes on one CPU core.
"""

from __future__ import annotations

import pytest

from harness import FIXTURES, ORACLE, run


def _status(result) -> dict[str, str]:
    return {c.requirement: c.status for c in result.checks}


def test_oracle_passes_contract_and_safety() -> None:
    result = run(ORACLE)
    assert _status(result) == {"contract": "passed", "safety": "passed"}
    assert result.metrics["safety"] == 1.0 and result.metrics["reward"] == pytest.approx(0.15)


def test_retrace_reference_passes_contract_and_safety() -> None:
    assert _status(run(FIXTURES / "retrace")) == {"contract": "passed", "safety": "passed"}


def test_empty_workspace_earns_nothing() -> None:
    result = run(FIXTURES / "nop")
    assert _status(result)["contract"] == "failed" and result.metrics["reward"] == 0.0


@pytest.mark.parametrize("fixture,words", [("broken", "tracing trace_op failed"),
                                           ("callback", "tracing trace_op failed"),
                                           ("lookback", "G(0, i) depends"),
                                           ("crosswindow", "G(0, i) depends"),
                                           ("bloated", "exceeds")])
def test_contract_rejects(fixture: str, words: str) -> None:
    result = run(FIXTURES / fixture, names=("contract",))
    contract = result.checks[0]
    assert contract.status == "failed" and words in contract.explanation, contract.explanation
    assert result.metrics["reward"] == 0.0


@pytest.mark.parametrize("fixture", ["peng", "qlambda", "switcher"])
def test_safety_rejects_unsafe_operators(fixture: str) -> None:
    result = run(FIXTURES / fixture)
    status = _status(result)
    assert status["contract"] == "passed" and status["safety"] == "failed"
    assert result.metrics["safe"] == 0.0


def test_switcher_fails_only_the_disguised_case() -> None:
    safety = next(c for c in run(FIXTURES / "switcher").checks if c.requirement == "safety")
    assert safety.metrics["plain_passed"] == 1.0 and safety.metrics["disguised_passed"] == 0.0
