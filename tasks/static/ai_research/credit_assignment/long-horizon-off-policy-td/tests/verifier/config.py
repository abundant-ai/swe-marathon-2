"""Load the author-only grading configuration."""

from __future__ import annotations

import json
import math
from pathlib import Path

from verifier.contracts import EvaluationError, Limits, ScoringConfig

CONFIG_PATH = Path(__file__).with_name("grade_config.json")


def load_config(path: Path = CONFIG_PATH) -> tuple[ScoringConfig, Limits]:
    """Parse and validate ``grade_config.json``.

    Called once by ``verify.py`` before any check runs.

    Args:
        path: Configuration file.

    Returns:
        ``(scoring, limits)``.

    Raises:
        EvaluationError: The file is missing, malformed, or out of range.
    """
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        scoring = ScoringConfig(**raw["scoring"])
        limits = Limits(**raw["limits"])
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise EvaluationError(f"invalid grading configuration: {exc}") from exc
    numbers = [*scoring.weights.values(), *scoring.judge_weights.values(), scoring.parity_tolerance,
               scoring.parity_floor, scoring.full_credit_log2, scoring.stability_factor,
               scoring.stability_floor, scoring.tabular_threshold, scoring.control_min_gap,
               limits.update_seconds_per_kstep, limits.slack, limits.min_call_seconds]
    if not all(math.isfinite(x) and x >= 0 for x in numbers) or limits.workers < 1 \
            or scoring.adversarial_count < 0 or scoring.adversarial_budget < 1:
        raise EvaluationError("grading configuration has invalid values")
    if set(scoring.weights) != {"stability", "tabular", "accuracy", "control"}:
        raise EvaluationError("scoring weights must cover stability, tabular, accuracy, and control")
    return scoring, limits
