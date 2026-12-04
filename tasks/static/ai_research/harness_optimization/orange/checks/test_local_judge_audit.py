"""Check that the author audit detects corrupted evidence without regrading it."""

from typing import Any

import pytest
from local_oracle.audit import audit_question
from verifier.onyx.vendor.prompts import (
    ANSWER_CITATION_STRIPPING_PROMPT,
    ANSWER_WHOLISTIC_EVALUATION_PROMPT,
    INDIVIDUAL_FACT_VALIDATOR_PROMPT,
)


@pytest.fixture
def judge_record() -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Supply a recorded decision chain with a harmless inline citation removal.

    Returns:
        A private case, CLI answer, and raw judge record using the real templates.
        The audit receives no models or credentials.
    """
    case = {
        "question_id": "q-test",
        "question_type": "basic",
        "question": "Who owns Cedar?",
        "gold_answer": "Ada owns Cedar.",
        "answer_facts": ["Ada owns Cedar."],
    }
    answer = {"answer": "Ada owns Cedar. [e0]", "citations": []}
    stripped = "Ada owns Cedar."
    result = {
        "question_id": "q-test",
        "stripped_answer": stripped,
        "answer_correct": True,
        "correctness_reasoning": "Owner matches.",
        "completeness_pct": 100.0,
        "model_calls": [
            {
                "kind": "strip",
                "prompt": ANSWER_CITATION_STRIPPING_PROMPT.format(
                    answer_string=answer["answer"]
                ),
                "output": stripped,
            },
            {
                "kind": "correctness",
                "prompt": ANSWER_WHOLISTIC_EVALUATION_PROMPT.format(
                    query=case["question"],
                    gold_answer=case["gold_answer"],
                    candidate_answer=stripped,
                ),
                "output": {"aligned": "yes", "reason": "Owner matches."},
            },
            {
                "kind": "fact",
                "prompt": INDIVIDUAL_FACT_VALIDATOR_PROMPT.format(
                    answer=stripped, statement=case["answer_facts"][0]
                ),
                "output": {"verdict": "yes"},
            },
        ],
    }
    return case, answer, result


def test_citation_removal_preserves_audited_prose(
    judge_record: tuple[dict[str, Any], dict[str, Any], dict[str, Any]],
) -> None:
    """Accept matching calls while distinguishing citation removal from rewriting.

    Args:
        judge_record: Complete recorded decision chain with an evidence marker.
    """
    reviewed = audit_question(*judge_record, {})
    assert reviewed["mechanical_errors"] == []
    assert not reviewed["substantive_stripping_change"]


def test_changed_stripping_response_is_detected(
    judge_record: tuple[dict[str, Any], dict[str, Any], dict[str, Any]],
) -> None:
    """Reject a saved answer that differs from the actual stripping response.

    Args:
        judge_record: A complete chain whose intermediary response is corrupted.
    """
    case, answer, result = judge_record
    result["model_calls"][0]["output"] = "Ben owns Cedar."
    reviewed = audit_question(case, answer, result, {})
    assert (
        "Scored answer differs from the recorded stripping response"
        in reviewed["mechanical_errors"]
    )


def test_missing_fact_and_changed_metric_are_detected(
    judge_record: tuple[dict[str, Any], dict[str, Any], dict[str, Any]],
) -> None:
    """Detect a missing required decision and an incompatible published metric.

    Args:
        judge_record: Saved result with its fact call removed but score unchanged.
    """
    case, answer, result = judge_record
    result["model_calls"].pop()
    reviewed = audit_question(case, answer, result, {})
    assert "Fact 0 has 0 matching responses" in reviewed["mechanical_errors"]
    assert (
        "Completeness does not equal the proportion of yes fact decisions"
        in reviewed["mechanical_errors"]
    )
