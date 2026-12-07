"""Development checks for the verifier: scoring rules, the registry, and fixture submissions.

Fixture submissions in ``checks/fixtures`` are graded on a tiny ladder with
hand-written reference results, so these checks do not need the private
ladder or a calibration run.
"""

from __future__ import annotations

import json
import math
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "common"), str(ROOT / "tests")]

from verifier.config import load_config  # noqa: E402
from verifier.ladder import Case, adversarial_cases, load_ladder  # noqa: E402
from verifier.registry import CHECKS  # noqa: E402
from verifier.scoring import (  # noqa: E402
    accuracy_value,
    combine,
    control_value,
    normalized_return,
    pointwise_worst,
    stability_pass,
    tabular_value,
)

SCORING, LIMITS, JUDGE = load_config()

TINY = [
    Case("contract-tile", "contract", "key_door",
         {"length": 20, "n_distractors": 2, "gamma": 0.99, "epsilon": 0.3, "feature": "tile", "seed": 1},
         "evaluation", 6000, (3,)),
    Case("contract-control", "contract", "key_door",
         {"length": 10, "n_distractors": 2, "gamma": 0.99, "epsilon": 0.3, "feature": "one_hot"},
         "control", 3000, (4,)),
    Case("stability-00-two_state", "stability", "two_state", {"gamma": 0.99}, "evaluation", 6000, (5,)),
    Case("tabular-00-key_door", "tabular", "key_door",
         {"length": 10, "n_distractors": 1, "gamma": 0.9, "epsilon": 0.3, "feature": "one_hot"},
         "evaluation", 6000, (6,)),
    Case("accuracy-t1-00-key_door", "accuracy", "key_door",
         {"length": 20, "n_distractors": 2, "gamma": 0.99, "epsilon": 0.3, "feature": "tile", "seed": 2},
         "evaluation", 6000, (7,), 1),
    Case("control-00-key_door", "control", "key_door",
         {"length": 10, "n_distractors": 2, "gamma": 0.99, "epsilon": 0.3, "feature": "one_hot"},
         "control", 3000, (8,)),
]
REFERENCES = {
    "stability-00-two_state": {"stable_curve": [0.5] * 5},
    "tabular-00-key_door": {"best_area": 0.2, "best_name": "retrace"},
    "accuracy-t1-00-key_door": {"best_area": 0.2, "best_name": "retrace"},
    "control-00-key_door": {"best_normalized": 0.5, "best_name": "retrace"},
}


def test_registry_is_complete_and_ordered() -> None:
    names = [c.name for c in CHECKS]
    assert names == ["contract", "stability", "tabular", "accuracy", "control", "formal", "theory", "report"]
    assert [c.name for c in CHECKS if c.mandatory] == ["contract"]
    assert set(SCORING.weights) == set(names[1:]) - {"formal"}


def test_accuracy_value_rewards_only_improvement() -> None:
    assert accuracy_value(math.inf, 0.1, SCORING) == 0.0
    assert accuracy_value(0.5, 0.1, SCORING) == 0.0
    assert accuracy_value(0.1, 0.1, SCORING) == 0.0
    assert accuracy_value(0.105, 0.1, SCORING) == 0.0
    # Credit is relative: an eightfold smaller error, or zero error, earns full credit on any case.
    assert accuracy_value(0.1 / 8, 0.1, SCORING) == pytest.approx(1.0)
    assert accuracy_value(0.0, 1e-4, SCORING) == pytest.approx(1.0)
    assert accuracy_value(0.1 / 2, 0.1, SCORING) == pytest.approx(1 / 3)
    assert accuracy_value(1e-5 / 2, 1e-5, SCORING) == pytest.approx(1 / 3)
    # Against a reference at zero error, only zero error (within the guard) earns credit.
    assert accuracy_value(0.0, 0.0, SCORING) == pytest.approx(1.0)
    assert accuracy_value(1e-6, 0.0, SCORING) == 0.0


def test_tabular_value_needs_convergence_and_improvement() -> None:
    assert tabular_value(False, 0.1, 0.1, SCORING) == 0.0
    assert tabular_value(True, 0.1, 0.1, SCORING) == pytest.approx(0.5)
    assert tabular_value(True, 0.1 / 8, 0.1, SCORING) == pytest.approx(1.0)
    assert tabular_value(False, 0.1 / 8, 0.1, SCORING) == pytest.approx(0.5)
    assert tabular_value(True, 0.1 / 8, 0.1, SCORING, stable=False) == pytest.approx(0.5)
    assert tabular_value(False, 0.1 / 8, 0.1, SCORING, stable=False) == 0.0


def test_stability_and_control_rules() -> None:
    reference = [0.1, 0.1, 0.1, 0.1, 0.1]
    assert stability_pass([0.1] * 20, reference, SCORING)
    assert not stability_pass([0.5] * 20, reference, SCORING)
    assert not stability_pass([0.1] * 19 + [math.inf], reference, SCORING)
    # An oscillating run fails on any late checkpoint above the allowance, not on its average.
    assert not stability_pass([0.0] * 15 + [0.1, 0.3, 0.1, 0.1, 0.1], reference, SCORING)
    # The reference is the worst seed at each checkpoint, compared point by point.
    assert pointwise_worst([[0.1, 0.4, 0.1, 0.1, 0.1], [0.2, 0.1, 0.1, 0.1, 0.3]]) == [0.2, 0.4, 0.1, 0.1, 0.3]
    assert stability_pass([0.0] * 15 + [0.4, 0.8, 0.2, 0.2, 0.6], [0.2, 0.4, 0.1, 0.1, 0.3], SCORING)
    assert normalized_return(1.0, 1.0, 0.0) == 1.0
    assert control_value(-math.inf, 0.5, SCORING) == 0.0
    assert control_value(0.5, 0.5, SCORING) == pytest.approx(0.5)
    assert control_value(1.0, 0.5, SCORING) == pytest.approx(1.0)
    # Within 0.01 of optimal is full credit, even when the reference is optimal too.
    assert control_value(0.995, 1.0, SCORING) == pytest.approx(1.0)
    assert control_value(1.0, 1.0, SCORING) == pytest.approx(1.0)
    # No learning (uniform, normalized 0) earns nothing even against a reference worse than uniform.
    assert control_value(0.0, -0.216, SCORING) == 0.0
    assert control_value(0.5, -0.216, SCORING) == pytest.approx(0.5 + 0.5 * 0.5)


def test_combine_is_gated() -> None:
    full = dict.fromkeys(SCORING.weights, 1.0)
    assert combine(full, True, SCORING) == pytest.approx(1.0)
    assert combine(full, False, SCORING) == 0.0


def test_adversarial_cases_depend_on_salt() -> None:
    a, b = adversarial_cases(1, 4, 1000, 1), adversarial_cases(2, 4, 1000, 1)
    assert [c.params for c in a] == [c.params for c in adversarial_cases(1, 4, 1000, 1)]
    assert [c.params for c in a] != [c.params for c in b]


@pytest.fixture(scope="module")
def private(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("private")
    (path / "ladder.json").write_text(json.dumps({"cases": [c.record() for c in TINY]}))
    (path / "reference_results.json").write_text(json.dumps({"cases": REFERENCES}))
    assert len(load_ladder(path / "ladder.json")["contract"]) == 2
    return path


def grade(fixture: str, private: Path, tmp_path: Path) -> tuple[int, dict | None]:
    out = tmp_path / "out"
    cmd = [sys.executable, "-I", "-B", str(ROOT / "tests" / "verify.py"), "--app", str(ROOT / "checks" / "fixtures" / fixture),
           "--library", str(ROOT / "common"), "--private", str(private), "--output", str(out),
           "--scratch", str(tmp_path / "scratch"), "--sandbox-user", "", "--quick", "--no-judges", "--salt", "1"]
    status = subprocess.run(cmd, capture_output=True, text=True, check=False).returncode
    metrics = out / "metrics.json"
    return status, json.loads(metrics.read_text()) if metrics.exists() else None


def statuses(metrics: dict) -> dict[str, str]:
    return {c["requirement"]: c["status"] for c in metrics["checks"]}


def test_reference_fixture_passes_contract(private: Path, tmp_path: Path) -> None:
    status, metrics = grade("retrace", private, tmp_path)
    assert status == 0 and metrics is not None
    assert statuses(metrics)["contract"] == "passed"
    # Retrace diverges on the stability counterexample, and a failed scored check rules out a pass.
    assert statuses(metrics)["stability"] == "failed" and not metrics["passed"]
    assert 0.0 < metrics["metrics"]["reward"] <= 1.0
    assert json.loads((tmp_path / "out" / "reward.json").read_text())["reward"] == metrics["metrics"]["reward"]


def explanation(metrics: dict, name: str) -> str:
    return next(c["explanation"] for c in metrics["checks"] if c["requirement"] == name)


@pytest.mark.parametrize(("fixture", "reason"), [
    ("broken", ""), ("nonlinear", "not linear"), ("impure", "not linear|changed the learner's values"),
    ("slow", "time limit"), ("untested", "no unit tests"), ("mutating", "different values at checkpoint|changed the learner's state"),
    ("nanprobe", "non-finite"), ("bloated", "GiB of memory"), ("overtime", "benchmark: update took"),
    ("skipped", "no unit test in td_learner passed"), ("returning", "update must return None"),
    ("counting", "changed the learner's state")])
def test_contract_violations_get_zero(fixture: str, reason: str, private: Path, tmp_path: Path) -> None:
    status, metrics = grade(fixture, private, tmp_path)
    assert status == 0 and metrics is not None
    assert not metrics["passed"] and metrics["metrics"]["reward"] == 0.0
    assert statuses(metrics)["contract"] == "failed"
    assert any(r in explanation(metrics, "contract") for r in reason.split("|"))
    assert all(s == "skipped" for name, s in statuses(metrics).items() if name != "contract")


def test_large_finite_initial_values_are_allowed(private: Path, tmp_path: Path) -> None:
    status, metrics = grade("optimistic", private, tmp_path)
    assert status == 0 and metrics is not None
    assert statuses(metrics)["contract"] == "passed", explanation(metrics, "contract")
    # This fixture has no paper, so it does not pass even though it earns partial reward.
    assert not metrics["passed"] and metrics["metrics"]["paper_present"] == 0.0


def test_missing_submission_is_a_candidate_failure(private: Path, tmp_path: Path) -> None:
    status, metrics = grade("does-not-exist", private, tmp_path)
    assert status == 0 and metrics is not None and metrics["metrics"]["reward"] == 0.0


def test_evaluation_error_leaves_no_reward(tmp_path: Path) -> None:
    out = tmp_path / "out"
    out.mkdir()
    (out / "reward.txt").write_text("1.0\n")
    cmd = [sys.executable, "-I", "-B", str(ROOT / "tests" / "verify.py"), "--app", str(ROOT / "checks" / "fixtures" / "retrace"),
           "--library", str(ROOT / "common"), "--private", str(tmp_path / "missing"), "--output", str(out),
           "--scratch", str(tmp_path / "scratch"), "--sandbox-user", ""]
    assert subprocess.run(cmd, capture_output=True, check=False).returncode == 2
    assert not list(out.glob("reward*")) and (out / "evaluation_error.txt").exists()
