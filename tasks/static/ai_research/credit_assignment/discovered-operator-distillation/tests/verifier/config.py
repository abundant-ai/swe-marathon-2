"""Load the author-only grading configuration."""

from __future__ import annotations

import json
import math
from pathlib import Path

from verifier.contracts import EvaluationError, JudgeSettings, Limits, ScoringConfig

CONFIG_PATH = Path(__file__).with_name("grade_config.json")
COMPONENTS = ("learned", "fidelity", "safe", "safety", "control", "theory", "report")


def load_config(path: Path = CONFIG_PATH) -> tuple[ScoringConfig, Limits, JudgeSettings]:
    """Parse and validate ``grade_config.json``; called once by ``verify.py``.

    Returns:
        ``(scoring, limits, judge)``.

    Raises:
        EvaluationError: The file is missing, malformed, or out of range.
    """
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        scoring = ScoringConfig(**raw["scoring"])
        limits = Limits(**raw["limits"])
        judge = JudgeSettings(**raw["judge"])
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise EvaluationError(f"invalid grading configuration: {exc}") from exc
    if set(scoring.weights) != set(COMPONENTS):
        raise EvaluationError(f"weights must cover exactly {COMPONENTS}")
    if not math.isclose(sum(scoring.weights.values()), 1.0, abs_tol=1e-9):
        raise EvaluationError("weights must sum to 1")
    numbers = [*scoring.weights.values(), scoring.tau, scoring.parity_factor, scoring.heldout_share,
               scoring.safety_eval_share, scoring.adversarial_penalty, scoring.residual_tolerance,
               scoring.modulus_cap, scoring.modulus_slack, scoring.control_min_gap,
               limits.rule_seconds, limits.benchmark_slack, limits.slack, limits.min_call_seconds, limits.load_seconds]
    if not all(math.isfinite(x) and x >= 0 for x in numbers):
        raise EvaluationError("grading configuration has invalid values")
    if not (0 <= scoring.heldout_share <= 1 and 0 <= scoring.safety_eval_share <= 1 and scoring.modulus_cap < 1
            and scoring.parity_factor >= 1 and 0 <= scoring.adversarial_penalty <= 1):
        raise EvaluationError("grading shares or thresholds out of range")
    if min(scoring.random_pairs, scoring.adversarial_steps, scoring.probes_per_cell, limits.workers) < 1:
        raise EvaluationError("counts must be positive")
    if not (2**30 <= limits.rss_bytes <= limits.address_bytes) or limits.package_bytes <= 0:
        raise EvaluationError("memory limits have invalid values")
    if judge.request_retries < 0 or judge.repair_retries < 0 or judge.max_output_tokens < 1 or not judge.model_env:
        raise EvaluationError("judge settings have invalid values")
    return scoring, limits, judge
