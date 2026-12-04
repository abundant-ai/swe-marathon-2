"""Test the weighted raw score, final reward ramp, and grading failures."""

from pathlib import Path

import pytest
from gmsh_verifier import runner
from gmsh_verifier.contracts import CheckResult, EvaluationError, VerificationContext


def ctx(tmp_path):
    return VerificationContext(
        app=tmp_path,
        data=tmp_path,
        gold=tmp_path,
        here=tmp_path,
        output=tmp_path,
        run=tmp_path,
        uid=0,
        workers=1,
        build_timeout=1,
        grade_timeout=1,
        cua_timeout=1,
    )


def patch(monkeypatch, build="passed", det=0.0, ux=0.0, cases_error=False):
    def b(c):
        return CheckResult("build", build, "")

    def cases(c):
        if cases_error:
            raise EvaluationError("grader broke")
        return CheckResult(
            "cases",
            "passed" if det == 1 else "failed",
            "",
            {"deterministic": det, "family/fmt": det},
        )

    def gui(c):
        return CheckResult(
            "gui_rubric", "passed" if ux == 1 else "failed", "", {"cua": ux}
        )

    monkeypatch.setattr(
        runner,
        "CHECKS",
        (
            ("build", b, ()),
            ("cases", cases, ("build",)),
            ("gui_rubric", gui, ("build",)),
        ),
    )


@pytest.mark.parametrize(
    ("det", "ux", "raw", "reward"),
    [
        (0, 0, 0, 0),
        (1, 0, 0.8, 0),
        (0, 1, 0.2, 0),
        (0.9, 0.9, 0.9, 0),
        (1, 0.55, 0.91, 0.1),
        (1, 0.75, 0.95, 0.5),
        (1, 0.95, 0.99, 0.9),
        (1, 1, 1, 1),
    ],
)
def test_weights(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    det: float,
    ux: float,
    raw: float,
    reward: float,
) -> None:
    """Apply the ramp once after combining both grading stages.

    Args:
        monkeypatch: Replaces the build and grading stages.
        tmp_path: Isolated verifier workspace.
        det: Deterministic score to inject.
        ux: GUI rubric score to inject.
        raw: Expected weighted aggregate.
        reward: Expected final reward.
    """
    patch(monkeypatch, det=det, ux=ux)
    result = runner.verify(ctx(tmp_path))
    assert result.metrics["raw_score"] == pytest.approx(raw)
    assert result.metrics["reward"] == pytest.approx(reward)
    assert result.passed == (det == 1 and ux == 1)
    assert result.metrics["family/fmt"] == det


def test_failed_build_scores_zero(monkeypatch, tmp_path):
    patch(monkeypatch, build="failed", det=1, ux=1)
    r = runner.verify(ctx(tmp_path))
    assert r.metrics["reward"] == 0
    assert [c.status for c in r.checks] == ["failed", "skipped", "skipped"]


def test_grader_failure_raises(monkeypatch, tmp_path):
    patch(monkeypatch, det=1, ux=1, cases_error=True)
    with pytest.raises(EvaluationError):
        runner.verify(ctx(tmp_path))


def test_published_weights():
    assert (runner.W_DETERMINISTIC, runner.W_UX) == (0.8, 0.2)
