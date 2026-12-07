"""Load and validate the author-only grading configuration."""

from __future__ import annotations

import json
import math
from pathlib import Path

from verifier.contracts import EvaluationError, JudgeSettings, Limits, ScoringConfig

CONFIG_PATH = Path(__file__).with_name("grade_config.json")
COMPONENTS = {"safety", "tabular", "deep_standard", "deep_delay", "theory", "report"}


def load_config(path: Path = CONFIG_PATH) -> tuple[ScoringConfig, Limits, JudgeSettings]:
    """Parse ``grade_config.json`` once, before any check runs.

    Returns:
        ``(scoring, limits, judge)``.

    Raises:
        EvaluationError: The file is missing, malformed, or out of range.
    """
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        scoring, limits, judge = ScoringConfig(**raw["scoring"]), Limits(**raw["limits"]), JudgeSettings(**raw["judge"])
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise EvaluationError(f"invalid grading configuration: {exc}") from exc
    if set(scoring.weights) != COMPONENTS or not math.isclose(sum(scoring.weights.values()), 1.0):
        raise EvaluationError("weights must cover every component and sum to 1")
    if set(scoring.theory_weights) != {"safety", "control", "credit", "deep"} \
            or not math.isclose(sum(scoring.theory_weights.values()), 1.0):
        raise EvaluationError("theory weights must cover the four results and sum to 1")
    numbers = [scoring.parity_share, scoring.tabular_tolerance, scoring.tabular_slack, scoring.tabular_gain_c,
               scoring.deep_gain_c, scoring.deep_min_gap, scoring.deep_final_fraction, scoring.contraction_margin,
               limits.benchmark_seconds, limits.reference_workload_seconds, limits.deep_time_ratio]
    if not all(math.isfinite(x) and x > 0 for x in numbers) or scoring.bootstrap_resamples < 100 \
            or limits.workers < 1 or limits.aux_bytes_per_seed < 1:
        raise EvaluationError("grading configuration has invalid values")
    return scoring, limits, judge
