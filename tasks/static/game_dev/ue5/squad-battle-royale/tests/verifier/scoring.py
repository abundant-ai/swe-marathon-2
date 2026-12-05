"""Turn per-criterion scores into the published reward.

The formula is `max(0, (sum_P s_i*w_i + sum_N h_j*w_j) / sum_P w_i)`: P are the
positive criteria, N the penalties (negative weights), `s` and `h` scores
between 0 and 1. Denominators are fixed by the rubric, never by what ran.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from typing import Literal

from .contracts import CheckResult, EvaluationError

LEVELS: tuple[Fraction, ...] = (
    Fraction(0),
    Fraction(1, 4),
    Fraction(1, 2),
    Fraction(3, 4),
    Fraction(1),
)
ALLOWED_WEIGHTS: frozenset[int] = frozenset({10, 7, 3, -3, -7, -10})
Kind = Literal["objective", "judged"]


@dataclass(frozen=True)
class Criterion:
    """One row of the rubric.

    Attributes:
        identifier: Stable criterion id, unique in the rubric.
        dimension: Verification dimension the criterion belongs to.
        weight: Points; negative for a penalty. Must be one of `ALLOWED_WEIGHTS`.
        kind: `objective` for scripted assertions, `judged` for the frame judge.
    """

    identifier: str
    dimension: str
    weight: int
    kind: Kind


def parse_rubric(rows: Sequence[Mapping[str, object]]) -> tuple[Criterion, ...]:
    """Validate rubric rows loaded from JSON and return them as criteria.

    Called once by the entry point before any session runs, so a malformed
    rubric stops the evaluation before it spends time.

    Args:
        rows: Mappings with `id`, `dimension`, `weight` and `kind`.

    Returns:
        The criteria in rubric order.

    Raises:
        EvaluationError: An id repeats, a weight is not allowed, a kind is
            unknown, or the rubric has no positive criterion.
    """
    criteria: list[Criterion] = []
    seen: set[str] = set()
    for row in rows:
        identifier, weight, kind = str(row["id"]), row["weight"], row["kind"]
        if identifier in seen:
            raise EvaluationError(f"Duplicate criterion {identifier}")
        if not isinstance(weight, int) or weight not in ALLOWED_WEIGHTS:
            raise EvaluationError(f"Criterion {identifier} has weight {weight!r}")
        if kind not in ("objective", "judged"):
            raise EvaluationError(f"Criterion {identifier} has kind {kind!r}")
        seen.add(identifier)
        criteria.append(Criterion(identifier, str(row["dimension"]), weight, kind))  # type: ignore[arg-type]
    if not any(criterion.weight > 0 for criterion in criteria):
        raise EvaluationError("The rubric has no positive criterion")
    return tuple(criteria)


def floor_level(passed: int, total: int) -> Fraction:
    """Score an objective criterion from how many of its assertions held.

    The score is the highest level that does not exceed the pass fraction, so
    full credit needs every assertion.

    Args:
        passed: Assertions that held.
        total: Assertions the criterion has. Must be positive.

    Returns:
        One of 0, 1/4, 1/2, 3/4 or 1.

    Raises:
        EvaluationError: `total` is not positive or `passed` is out of range.
    """
    if total <= 0 or not 0 <= passed <= total:
        raise EvaluationError(f"Cannot score {passed} of {total} assertions")
    share = Fraction(passed, total)
    return max(level for level in LEVELS if level <= share)


def reward(
    criteria: Sequence[Criterion], results: Sequence[CheckResult]
) -> dict[str, float]:
    """Combine one result per criterion into the reward and dimension scores.

    Args:
        criteria: The whole rubric, from `parse_rubric`.
        results: Exactly one result for each criterion. A skipped criterion
            must carry `score` 0. For a penalty, `score` is how far it applies.

    Returns:
        `reward` between 0 and 1, plus `dimension:<name>` for each dimension:
        that dimension's earned share of its positive points.

    Raises:
        EvaluationError: A criterion has no result, has more than one, a result
            names an unknown criterion, or a score is missing or outside 0..1.
    """
    scores: dict[str, Fraction] = {}
    known = {criterion.identifier for criterion in criteria}
    for result in results:
        if result.requirement not in known:
            raise EvaluationError(f"Result for unknown criterion {result.requirement}")
        if result.requirement in scores:
            raise EvaluationError(f"Two results for criterion {result.requirement}")
        score = result.measurements.get("score")
        if score is None or not 0 <= score <= 1:
            raise EvaluationError(f"Criterion {result.requirement} has score {score!r}")
        scores[result.requirement] = Fraction(score).limit_denominator(1000)
    missing = sorted(known - scores.keys())
    if missing:
        raise EvaluationError(f"No result for criteria: {', '.join(missing)}")
    positive = sum(criterion.weight for criterion in criteria if criterion.weight > 0)
    earned = sum(
        scores[criterion.identifier] * criterion.weight for criterion in criteria
    )
    metrics = {"reward": float(max(Fraction(0), Fraction(earned) / positive))}
    for dimension in dict.fromkeys(criterion.dimension for criterion in criteria):
        rows = [
            criterion
            for criterion in criteria
            if criterion.dimension == dimension and criterion.weight > 0
        ]
        points = sum(criterion.weight for criterion in rows)
        if points:
            got = sum(
                scores[criterion.identifier] * criterion.weight for criterion in rows
            )
            metrics[f"dimension:{dimension}"] = float(Fraction(got) / points)
    return metrics
