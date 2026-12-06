"""Load the author-only grading configuration."""

from __future__ import annotations

import json
import math
from pathlib import Path

from verifier.contracts import EvaluationError, JudgeSettings, Limits, ScoringConfig

CONFIG_PATH = Path(__file__).with_name("grade_config.json")


def load_config(path: Path = CONFIG_PATH) -> tuple[ScoringConfig, Limits, JudgeSettings]:
    """Parse and validate ``grade_config.json``.

    Called once by ``verify.py`` before any check runs.

    Args:
        path: Configuration file.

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
    numbers = [*scoring.weights.values(), scoring.accuracy_epsilon, scoring.full_credit_log2, scoring.stability_factor,
               scoring.stability_floor, scoring.tabular_threshold, scoring.control_min_gap,
               limits.update_seconds_per_kstep, limits.slack, limits.min_call_seconds,
               limits.benchmark_seconds, limits.benchmark_slack, limits.unit_test_seconds]
    if not all(math.isfinite(x) and x >= 0 for x in numbers) or limits.workers < 1 \
            or scoring.adversarial_count < 0 or scoring.adversarial_budget < 1:
        raise EvaluationError("grading configuration has invalid values")
    if set(scoring.weights) != {"stability", "tabular", "accuracy", "control", "theory", "report"}:
        raise EvaluationError("scoring weights must cover stability, tabular, accuracy, control, theory, and report")
    if not (2**30 <= limits.rss_bytes <= limits.memory_bytes) or limits.benchmark_slack < 1 \
            or limits.benchmark_seconds <= 0 or limits.unit_test_seconds <= 0 \
            or not limits.reference_workload_seconds > 0:
        raise EvaluationError("resource limits have invalid values")
    if not (0 <= scoring.formal_lemma_floor <= scoring.formal_full_floor <= 1) or limits.formal_build_seconds <= 0 \
            or limits.formal_memory_bytes < 2**30:
        raise EvaluationError("formal check settings have invalid values")
    if judge.request_retries < 0 or judge.repair_retries < 0 or judge.max_output_tokens < 1 \
            or not 1 <= judge.theory_samples <= 4:
        raise EvaluationError("judge settings have invalid values")
    return scoring, limits, judge
