"""Check the raw fraction and linear reward above 90%."""

from pathlib import Path

import pytest
from openfoam_verifier import runner
from openfoam_verifier.contracts import CheckResult, VerificationContext
from openfoam_verifier.contracts import Test as Case


def context(tmp_path, n_checks=(2, 2)):
    tests = tuple(
        Case(f"r{i}", "s", "p", tuple(f"c{j}" for j in range(n)), (), {}, 1.0)
        for i, n in enumerate(n_checks)
    )
    app = tmp_path / "app"
    app.mkdir(exist_ok=True)
    return VerificationContext(
        app=app,
        dataset=tmp_path,
        tests=tests,
        output=tmp_path,
        uid=0,
        gid=0,
        workers=1,
        build_timeout=1,
        work=tmp_path,
    )


def with_checks(monkeypatch, build_status, passed):
    def build(ctx):
        return CheckResult("build", build_status, "")

    def recorded(ctx):
        return CheckResult(
            "recorded_runs", "failed", "", {"checks_passed": float(passed)}
        )

    monkeypatch.setattr(
        runner,
        "CHECKS",
        (("build", build, ()), ("recorded_runs", recorded, ("build",))),
    )


def test_missing_compile_script_scores_zero(tmp_path):
    result = runner.verify(context(tmp_path))
    statuses = {c.requirement: c.status for c in result.checks}
    assert statuses == {
        "build": "failed",
        "recorded_runs": "skipped",
        "stdin": "skipped",
    }
    assert result.metrics["reward"] == 0.0 and not result.passed


def test_failed_build_scores_zero_even_if_runs_would_pass(tmp_path, monkeypatch):
    with_checks(monkeypatch, "failed", 4)
    assert runner.verify(context(tmp_path)).metrics["reward"] == 0.0


@pytest.mark.parametrize(
    ("passed", "reward"),
    [(0, 0), (75, 0), (90, 0), (91, 0.1), (95, 0.5), (99, 0.9), (100, 1)],
)
def test_reward_ramp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, passed: int, reward: float
) -> None:
    """Check the final reward and the original check-based diagnostics.

    Args:
        tmp_path: Isolated verifier workspace.
        monkeypatch: Replaces the build and replay stages.
        passed: Number of passing checks in a suite of 100.
        reward: Expected final reward for this number of passes.
    """
    with_checks(monkeypatch, "passed", passed)
    metrics = runner.verify(context(tmp_path, (100,))).metrics
    assert metrics["raw_score"] == passed / 100
    assert metrics["reward"] == pytest.approx(reward)
    assert metrics["resolved"] == (passed == 100)
    assert metrics["almost"] == (passed >= 95)


def test_almost_at_95_percent(tmp_path, monkeypatch):
    with_checks(monkeypatch, "passed", 19)
    assert runner.verify(context(tmp_path, (20,))).metrics["almost"] == 1.0
    with_checks(monkeypatch, "passed", 18)
    assert runner.verify(context(tmp_path, (20,))).metrics["almost"] == 0.0


def test_stdin_check_counts_toward_total_and_resolution(tmp_path, monkeypatch):
    def build(ctx):
        return CheckResult("build", "passed", "")

    def recorded(ctx):
        return CheckResult("recorded_runs", "passed", "", {"checks_passed": 8.0})

    def stdin_fail(ctx):
        return CheckResult(
            "stdin", "failed", "1 of 2", {"checks": 2.0, "checks_passed": 1.0}
        )

    def stdin_pass(ctx):
        return CheckResult(
            "stdin", "passed", "2 of 2", {"checks": 2.0, "checks_passed": 2.0}
        )

    monkeypatch.setattr(
        runner,
        "CHECKS",
        (
            ("build", build, ()),
            ("recorded_runs", recorded, ("build",)),
            ("stdin", stdin_fail, ("build",)),
        ),
    )
    res_fail = runner.verify(context(tmp_path, (8,)))
    assert res_fail.metrics["checks"] == 10.0
    assert res_fail.metrics["checks_passed"] == 9.0
    assert res_fail.metrics["resolved"] == 0.0
    assert not res_fail.passed

    monkeypatch.setattr(
        runner,
        "CHECKS",
        (
            ("build", build, ()),
            ("recorded_runs", recorded, ("build",)),
            ("stdin", stdin_pass, ("build",)),
        ),
    )
    res_pass = runner.verify(context(tmp_path, (8,)))
    assert res_pass.metrics["checks"] == 10.0
    assert res_pass.metrics["checks_passed"] == 10.0
    assert res_pass.metrics["resolved"] == 1.0
    assert res_pass.metrics["reward"] == 1.0
    assert res_pass.passed
