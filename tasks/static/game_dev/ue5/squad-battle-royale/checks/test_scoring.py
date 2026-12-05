"""Author checks for the reward formula and the verifier's output handling."""

from __future__ import annotations

import sys
from fractions import Fraction
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))

import verify as entry
from verifier.contracts import CheckResult, EvaluationError, VerificationResult
from verifier.scoring import Criterion, floor_level, parse_rubric, reward

RUBRIC = (
    Criterion("room.join", "room", 10, "objective"),
    Criterion("zone.wall", "zone", 7, "judged"),
    Criterion("zone.damage", "zone", 3, "objective"),
    Criterion("facade", "integrity", -7, "objective"),
)


def result(identifier: str, score: float) -> CheckResult:
    """Build a result with only the fields scoring reads.

    Args:
        identifier: Criterion id.
        score: Score between 0 and 1.

    Returns:
        A check result with that score.
    """
    return CheckResult(
        identifier, "passed" if score == 1 else "failed", "test", {"score": score}
    )


def test_floor_level_needs_every_assertion_for_full_credit() -> None:
    """Nine of ten assertions earn three quarters, not full credit."""
    assert floor_level(10, 10) == 1
    assert floor_level(9, 10) == Fraction(3, 4)
    assert floor_level(5, 10) == Fraction(1, 2)
    assert floor_level(1, 10) == 0
    with pytest.raises(EvaluationError):
        floor_level(0, 0)


def test_reward_uses_fixed_positive_denominator_and_penalties() -> None:
    """A penalty lowers the reward and never changes the denominator."""
    clean = [
        result("room.join", 1),
        result("zone.wall", 0.5),
        result("zone.damage", 1),
        result("facade", 0),
    ]
    metrics = reward(RUBRIC, clean)
    assert metrics["reward"] == pytest.approx((10 + 3.5 + 3) / 20)
    assert metrics["dimension:zone"] == pytest.approx(6.5 / 10)
    penalised = clean[:3] + [result("facade", 1)]
    assert reward(RUBRIC, penalised)["reward"] == pytest.approx((16.5 - 7) / 20)


def test_reward_never_goes_below_zero() -> None:
    """Penalties larger than what was earned clamp the reward at zero."""
    rows = [
        result("room.join", 0),
        result("zone.wall", 0),
        result("zone.damage", 0),
        result("facade", 1),
    ]
    assert reward(RUBRIC, rows)["reward"] == 0


def test_missing_duplicate_or_unknown_results_are_evaluation_errors() -> None:
    """Incomplete evidence stops the evaluation; it is not scored as zero."""
    with pytest.raises(EvaluationError):
        reward(RUBRIC, [result("room.join", 1)])
    full = [result(criterion.identifier, 1) for criterion in RUBRIC]
    with pytest.raises(EvaluationError):
        reward(RUBRIC, full + [result("room.join", 1)])
    with pytest.raises(EvaluationError):
        reward(RUBRIC, full[:3] + [result("other", 1)])


def test_parse_rubric_rejects_bad_rows() -> None:
    """Weights outside the allowed set and repeated ids are refused."""
    good = [{"id": "a", "dimension": "room", "weight": 10, "kind": "objective"}]
    assert parse_rubric(good)[0].weight == 10
    with pytest.raises(EvaluationError):
        parse_rubric([{**good[0], "weight": 5}])
    with pytest.raises(EvaluationError):
        parse_rubric(good + good)
    with pytest.raises(EvaluationError):
        parse_rubric([{**good[0], "weight": -3}])


def test_publish_writes_reward_last_and_clear_stale_removes_old_files(
    tmp_path: Path,
) -> None:
    """An earlier reward is gone before a new attempt, and a full result is stored."""
    (tmp_path / "reward.txt").write_text("1\n")
    entry.clear_stale(tmp_path)
    assert not (tmp_path / "reward.txt").exists()
    checks = tuple(result(criterion.identifier, 1) for criterion in RUBRIC[:3]) + (
        result("facade", 0),
    )
    entry.publish(VerificationResult(True, checks, reward(RUBRIC, checks)), tmp_path)
    assert (tmp_path / "reward.txt").read_text() == "1.000000\n"
    assert (tmp_path / "checks.json").exists()


def test_unfinished_verifier_exits_without_a_reward(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Until sessions exist the entry point fails and leaves no reward file."""
    (tmp_path / "reward.txt").write_text("1\n")
    monkeypatch.setenv("VERIFIER_OUT", str(tmp_path))
    monkeypatch.setenv("VERIFIER_PRIVATE", str(tmp_path / "private"))
    assert entry.main() == 3
    assert not (tmp_path / "reward.txt").exists()
    assert (tmp_path / "evaluation-error.txt").exists()
