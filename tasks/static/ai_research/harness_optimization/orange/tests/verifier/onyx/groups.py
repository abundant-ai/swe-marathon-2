"""Report original and extension quality without changing per-question weights."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from verifier.contracts import HeldOutCase
from verifier.onyx.evaluation import aggregate_onyx


def group_metrics(
    cases: Sequence[HeldOutCase], judgments: list[dict[str, Any]]
) -> dict[str, float]:
    """Calculate separate means using the same included-question policy.

    Args:
        cases: All assigned cases, including cases excluded for provider failure.
        judgments: Native outcomes for included cases, retaining candidate zeros.

    Returns:
        Assigned, scored and excluded counts for each group, plus its native
        overall score when at least one outcome exists. These diagnostics never
        replace the equally weighted combined mean.
    """
    groups: dict[str, set[int]] = {"original": set(), "extension": set()}
    for case in cases:
        group = "extension" if case.family else "original"
        groups[group].add(case.question_id)
        if case.family:
            groups.setdefault(f"family_{case.family}", set()).add(case.question_id)
    metrics: dict[str, float] = {}
    for name, identities in groups.items():
        selected = [row for row in judgments if row["question_id"] in identities]
        metrics[f"{name}_assigned_questions"] = float(len(identities))
        metrics[f"{name}_scored_questions"] = float(len(selected))
        metrics[f"{name}_api_excluded_questions"] = float(
            len(identities) - len(selected)
        )
        if selected:
            metrics[f"{name}_quality_percent"] = float(
                aggregate_onyx(selected)["combined_correctness_completeness_score"]
            )
    return metrics
