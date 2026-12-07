"""Load ``grade_config.json``: limits, reward constants, and judge settings."""

from __future__ import annotations

import json
import math
from pathlib import Path

from verifier.contracts import EvaluationError, JudgeSettings, Limits, Scoring

CONFIG = Path(__file__).resolve().parent / "grade_config.json"
COMPONENTS = ("consistency", "shapley", "counterfactual", "fidelity", "control", "theory", "report")


def load_config(path: Path = CONFIG) -> tuple[Limits, Scoring, JudgeSettings]:
    """Read and validate the configuration.

    Raises:
        EvaluationError: The file is missing or inconsistent.
    """
    try:
        raw = json.loads(path.read_text())
        limits = Limits(**raw["limits"])
        scoring = Scoring(**raw["scoring"])
        judge = JudgeSettings(**raw["judge"])
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise EvaluationError(f"bad grade_config.json: {exc}") from exc
    if sorted(scoring.weights) != sorted(COMPONENTS) or not math.isclose(sum(scoring.weights.values()), 1.0):
        raise EvaluationError("reward weights must cover every component and sum to 1")
    if limits.workers < 1 or limits.rss_bytes >= limits.address_bytes:
        raise EvaluationError("inconsistent limits")
    return limits, scoring, judge
