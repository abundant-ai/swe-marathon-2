"""Publish K x Q: interface gate times Onyx answer quality."""

from __future__ import annotations

import math
from collections.abc import Sequence

from verifier.config import ScoringConfig
from verifier.contracts import CheckResult, EvaluationError, VerificationResult
from verifier.reward_rule import final_reward


def aggregate_results(
    checks: Sequence[CheckResult], config: ScoringConfig
) -> VerificationResult:
    """Publish the native overall percentage on Harbor's zero-to-one scale.

    The reward is the raw dataset score: the mean over the questions that were
    scored. Questions left out because the judge or provider failed do not
    lower it; coverage_percent reports how many were scored. A run that scored
    too few questions is not given a zero: it cannot be evaluated, so this
    raises and no reward is published.

    Args:
        checks: Complete registry outcomes, including failures and skips.
        config: Trusted settings; only min_coverage_percent matters here.

    Returns:
        Reward K x Q. Q is Onyx overall / 100. K is 1 when every functional
        check passes and 0 otherwise. Raw answer quality remains available in
        the metrics.

    Raises:
        EvaluationError: A completed accuracy result lacks a valid native score,
            or fewer than min_coverage_percent of the questions were scored.
    """
    metrics = {key: value for check in checks for key, value in check.metrics.items()}
    accuracy = next(
        (check for check in checks if check.requirement == "holdout_accuracy"), None
    )
    score = metrics.get("combined_correctness_completeness_score", 0.0)
    if (
        (
            accuracy is not None
            and accuracy.status == "passed"
            and "combined_correctness_completeness_score" not in metrics
        )
        or not math.isfinite(score)
        or not 0 <= score <= 100
    ):
        raise EvaluationError("Invalid Onyx overall score")
    assigned = metrics.get("holdout_questions", 0)
    scored = metrics.get("scored_questions", 0)
    if accuracy and "combined_correctness_completeness_score" in metrics:
        if (
            assigned <= 0
            or not 0 <= scored <= assigned
            or not float(assigned).is_integer()
            or not float(scored).is_integer()
        ):
            raise EvaluationError("Invalid holdout coverage counts")
        if "scored_questions" not in metrics:
            raise EvaluationError("Missing scored-question count")
        coverage = 100 * scored / assigned
        if coverage < config.min_coverage_percent:
            raise EvaluationError(
                f"Could not evaluate: only {int(scored)} of {int(assigned)} questions were scored "
                f"({coverage:.1f}%, minimum {config.min_coverage_percent:g}%); "
                "the rest were excluded for API failures"
            )
    functional = [check for check in checks if check.requirement != "holdout_accuracy"]
    # K: a failed or skipped functional check withholds the whole reward.
    contract_passed = bool(functional) and all(
        check.status == "passed" for check in functional
    )
    metrics.update(
        {
            "functional_fraction": sum(check.status == "passed" for check in functional)
            / len(functional)
            if functional
            else 0.0,
            "raw_onyx_reward": score / 100,
            "contract_passed": float(contract_passed),
            "coverage_percent": 100 * scored / assigned if assigned else 0.0,
            # The rule this task shares with the other harness optimization task.
            "reward": final_reward(score / 100, contract_passed),
        }
    )
    return VerificationResult(
        all(check.status == "passed" for check in checks), tuple(checks), metrics
    )
