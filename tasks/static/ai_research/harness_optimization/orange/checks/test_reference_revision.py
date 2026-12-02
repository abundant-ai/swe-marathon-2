"""Prevent revised comparisons from mixing prompts, answers, or chosen scores."""

from __future__ import annotations

from copy import deepcopy

import pytest
from multihop.revision import (
    merge_revision_results,
    select_saved_answers,
    validate_revision,
)


@pytest.mark.parametrize(
    "defect",
    ["none", "changed_prompt_reused", "undeclared_edit", "removed_case", "overlap"],
)
def test_revision_treatment_matches_the_actual_change(defect: str) -> None:
    """Saved answers are reusable only for unchanged question text.

    Args:
        defect: Valid declared revision or an invalid comparison mutation.
    """
    before = [
        {"question_id": "a", "question": "Old scope", "gold_answer": "A"},
        {"question_id": "b", "question": "Unchanged question", "gold_answer": "B"},
        {"question_id": "c", "question": "Unaffected", "gold_answer": "C"},
    ]
    after = deepcopy(before)
    after[0]["question"] = "Clarified scope"
    after[1]["gold_answer"] = "Corrected B"
    regenerate, rejudge = ["a"], ["b"]
    if defect == "changed_prompt_reused":
        after[1]["question"] = "New question"
    elif defect == "undeclared_edit":
        after[2]["gold_answer"] = "Different C"
    elif defect == "removed_case":
        after.pop()
    elif defect == "overlap":
        rejudge.append("a")
    if defect == "none":
        validate_revision(before, after, regenerate, rejudge)
    else:
        with pytest.raises(ValueError):
            validate_revision(before, after, regenerate, rejudge)


def test_saved_answer_rebinding_preserves_content_and_failure_status() -> None:
    """Reordering a subset cannot change answer content or manufacture an outcome."""
    before = [
        {"question_id": "a", "question": "First"},
        {"question_id": "b", "question": "Second"},
    ]
    generation = {
        "answers": [
            {
                "question_id": 1,
                "question": "Second",
                "answer": "Exact saved answer",
                "citations": [{"doc_id": "d", "quote": "Original quote"}],
            }
        ],
        "errors": {},
        "api_failures": {"0": "Provider outage"},
        "attempts": {"0": 4, "1": 1},
    }
    original = deepcopy(generation)
    result = select_saved_answers(before, before[::-1], generation)
    assert result["answers"][0] == {**original["answers"][0], "question_id": 0}
    assert result["api_failures"] == {"1": "Provider outage"}
    assert result["attempts"] == {"0": 1, "1": 4}
    assert generation == original
    with pytest.raises(ValueError, match="different question"):
        select_saved_answers(
            before,
            before,
            {
                **generation,
                "answers": [{**generation["answers"][0], "question": "Forged"}],
            },
        )
    with pytest.raises(ValueError, match="changed question"):
        select_saved_answers(
            before, [{"question_id": "b", "question": "Changed"}], generation
        )


@pytest.mark.parametrize(
    "defect", ["none", "missing_update", "duplicate", "unaffected_update"]
)
def test_revision_merge_uses_declared_new_results_even_when_lower(defect: str) -> None:
    """Never cherry-pick the higher of the old and newly measured outcomes.

    Args:
        defect: Complete replacement or malformed update membership.
    """
    before = [
        {"question_id": "a", "question": "Old", "gold_answer": "A"},
        {"question_id": "b", "question": "Same", "gold_answer": "B"},
        {"question_id": "c", "question": "Unaffected", "gold_answer": "C"},
    ]
    after = [
        {**before[0], "question": "New"},
        {**before[1], "gold_answer": "Correct B"},
        before[2],
    ]
    old = [
        {"question_id": i, "score": 100, "provenance": "previous"}
        for i in ("a", "b", "c")
    ]
    updates = [
        {"question_id": i, "score": 0, "provenance": "revision"} for i in ("a", "b")
    ]
    if defect == "missing_update":
        updates.pop()
    elif defect == "duplicate":
        updates.append(updates[0])
    elif defect == "unaffected_update":
        updates.append({"question_id": "c", "score": 0})
    if defect == "none":
        result = merge_revision_results(before, after, old, updates, ["a"], ["b"])
        assert result[:2] == updates
        assert result[2] == old[2]
        assert all(row["score"] == 100 for row in old)
    else:
        with pytest.raises(ValueError):
            merge_revision_results(before, after, old, updates, ["a"], ["b"])
