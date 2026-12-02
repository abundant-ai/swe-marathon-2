"""Bind reference revisions and reused answers without changing unaffected results."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from copy import deepcopy
from typing import Any


def validate_revision(
    before: Sequence[Mapping[str, Any]],
    after: Sequence[Mapping[str, Any]],
    regenerate: Sequence[str],
    rejudge: Sequence[str],
) -> None:
    """Require exactly the declared corrections with stable question membership.

    Args:
        before: Previous frozen ordered cases.
        after: New frozen ordered cases.
        regenerate: Identities whose changed question text requires new answers.
        rejudge: Identities whose unchanged questions permit saved-answer reuse.

    Raises:
        ValueError: Membership, declared treatment, or an unaffected case changes.
    """
    identities = [row["question_id"] for row in before]
    if len(set(identities)) != len(identities) or identities != [
        row["question_id"] for row in after
    ]:
        raise ValueError("Revision must retain ordered, unique question membership")
    if (
        set(regenerate) & set(rejudge)
        or len(set(regenerate)) != len(regenerate)
        or len(set(rejudge)) != len(rejudge)
        or not set(regenerate) | set(rejudge) <= set(identities)
    ):
        raise ValueError("Invalid or overlapping revision treatments")
    for old, new in zip(before, after, strict=True):
        identity = old["question_id"]
        if identity in regenerate:
            if old["question"] == new["question"]:
                raise ValueError(
                    "Regenerated case must have an explicitly changed question"
                )
        elif old["question"] != new["question"]:
            raise ValueError("A changed question cannot reuse its saved answer")
        if identity not in set(regenerate) | set(rejudge) and old != new:
            raise ValueError("Undeclared case revision")
        if identity in rejudge and old == new:
            raise ValueError("Reference-only revision did not change its case")


def select_saved_answers(
    before: Sequence[Mapping[str, Any]],
    selected: Sequence[Mapping[str, Any]],
    generation: Mapping[str, Any],
) -> dict[str, Any]:
    """Reindex saved CLI answers only when their question text is identical.

    Args:
        before: Cases used to generate the original answer checkpoint.
        selected: Revised reference-only cases in the desired regrade ordering.
        generation: Original trusted checkpoint; never mutated by this function.

    Returns:
        A new checkpoint retaining answer text, citations, errors and attempts.

    Raises:
        ValueError: A case, echoed question, or original outcome cannot be bound.
    """
    original = {row["question_id"]: (i, row) for i, row in enumerate(before)}
    answers = {row["question_id"]: row for row in generation["answers"]}
    if len(answers) != len(generation["answers"]):
        raise ValueError("Duplicate original CLI answer indices")
    result: dict[str, Any] = {
        "answers": [],
        "errors": {},
        "api_failures": {},
        "attempts": {},
    }
    for index, case in enumerate(selected):
        old_index, old_case = original[case["question_id"]]
        if old_case["question"] != case["question"]:
            raise ValueError("Saved answer cannot be used for a changed question")
        if old_index in answers:
            row = deepcopy(answers[old_index])
            if row["question"] != case["question"]:
                raise ValueError("Saved answer echoes a different question")
            row["question_id"] = index
            result["answers"].append(row)
        for name in ("errors", "api_failures", "attempts"):
            if str(old_index) in generation[name]:
                result[name][str(index)] = generation[name][str(old_index)]
        if (
            old_index not in answers
            and str(index) not in result["errors"]
            and str(index) not in result["api_failures"]
        ):
            raise ValueError("Selected question has no trusted generation outcome")
    return result


def merge_revision_results(
    before: Sequence[Mapping[str, Any]],
    after: Sequence[Mapping[str, Any]],
    old_results: Sequence[dict[str, Any]],
    updates: Sequence[dict[str, Any]],
    regenerate: Sequence[str],
    rejudge: Sequence[str],
) -> list[dict[str, Any]]:
    """Replace only declared outcomes, never choose the better of two scores.

    Args:
        before: Original frozen cases.
        after: Reviewed new revision.
        old_results: Complete previous scored outcomes.
        updates: Complete regraded and regenerated outcomes for the declared set.
        regenerate: Cases answered again because their question changed.
        rejudge: Cases graded again using unchanged saved answer content.

    Returns:
        New ordered outcomes, retaining every unaffected result verbatim.

    Raises:
        ValueError: Any update is missing, duplicated, or outside the revision.
    """
    validate_revision(before, after, regenerate, rejudge)
    prior = {row["question_id"]: row for row in old_results}
    changed = {row["question_id"]: row for row in updates}
    if len(prior) != len(old_results) or set(prior) != {
        r["question_id"] for r in before
    }:
        raise ValueError("Previous comparison lacks complete unique results")
    if len(changed) != len(updates) or set(changed) != set(regenerate) | set(rejudge):
        raise ValueError("Revision outcomes do not match the declared changes")
    return [
        deepcopy(changed.get(row["question_id"], prior[row["question_id"]]))
        for row in after
    ]
