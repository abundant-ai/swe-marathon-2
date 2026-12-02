"""Generated upstream excerpts. Do not edit; run scripts/vendor_onyx.py."""

import json
import re
from concurrent.futures import ThreadPoolExecutor, as_completed

from verifier.onyx.transport import Message
from verifier.onyx.vendor.prompts import (
    ANSWER_CITATION_STRIPPING_PROMPT,
    ANSWER_WHOLISTIC_EVALUATION_PROMPT,
    INDIVIDUAL_FACT_VALIDATOR_PROMPT,
)

# The adapter binds a private model transport on each loaded module instance.
get_llm = None
_MAX_LLM_RETRIES = 3
_DSID_PATTERN = re.compile(r"dsid_[a-f0-9]{20,32}")


def extract_json_from_response(response: str) -> str:
    """
    Extract JSON from LLM response by finding the outermost JSON structure.

    Tries multiple strategies:
    1. Find first '{' or '[' and match with last '}' or ']'
    2. Fallback: Look for JSON in markdown code blocks
    3. Fallback: Use regex to find JSON object/array

    Args:
        response: The LLM response text.

    Returns:
        The extracted JSON string.
    """
    response = response.strip()

    # Strategy 1: Find outermost JSON structure
    first_brace = response.find("{")
    first_bracket = response.find("[")

    if first_brace != -1 or first_bracket != -1:
        if first_brace == -1:
            start = first_bracket
            close_char = "]"
        elif first_bracket == -1 or first_brace < first_bracket:
            start = first_brace
            close_char = "}"
        else:
            start = first_bracket
            close_char = "]"

        last_close = response.rfind(close_char)
        if last_close != -1 and last_close >= start:
            candidate = response[start : last_close + 1]
            # Validate it's parseable JSON before returning
            try:
                json.loads(candidate)
                return candidate
            except json.JSONDecodeError:
                pass  # Fall through to backup strategies

    # Strategy 2 (fallback): Try to find JSON in a markdown code block
    json_match = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", response)
    if json_match:
        candidate = json_match.group(1).strip()
        try:
            json.loads(candidate)
            return candidate
        except json.JSONDecodeError:
            pass

    # Strategy 3 (fallback): Regex for JSON object or array
    json_match = re.search(r"(\{[\s\S]*\}|\[[\s\S]*\])", response)
    if json_match:
        return json_match.group(1)

    return response


def _strip_dsid_references(text: str) -> str:
    """Remove dsid_<hex> strings and clean up surrounding artifacts."""
    cleaned = _DSID_PATTERN.sub("", text)
    # Collapse whitespace runs left behind by removals
    cleaned = re.sub(r" {2,}", " ", cleaned)
    return cleaned.strip()


def strip_answer_citations(answer: str) -> str:
    """Strip citations from an answer string using LLM, then remove dsid references."""
    prompt = ANSWER_CITATION_STRIPPING_PROMPT.format(answer_string=answer)

    for attempt in range(_MAX_LLM_RETRIES):
        try:
            llm = get_llm(tools=None, quiet=True)
            messages: list[Message] = [Message(role="user", content=prompt)]

            response = ""
            for chunk in llm.generate(messages):
                if isinstance(chunk, str):
                    response += chunk

            result = response.strip()
            result = result if result else answer
            return _strip_dsid_references(result)
        except Exception:
            if attempt == _MAX_LLM_RETRIES - 1:
                raise
    return _strip_dsid_references(answer)


def validate_single_fact(answer: str, statement: str) -> bool:
    """Check if a single fact is supported by the answer using LLM.

    Returns True if the first line of the model output contains "yes".
    """
    prompt = INDIVIDUAL_FACT_VALIDATOR_PROMPT.format(
        answer=answer,
        statement=statement,
    )

    for attempt in range(_MAX_LLM_RETRIES):
        try:
            llm = get_llm(tools=None, quiet=True)
            messages: list[Message] = [Message(role="user", content=prompt)]

            response = ""
            for chunk in llm.generate(messages):
                if isinstance(chunk, str):
                    response += chunk

            first_line = (
                response.strip().splitlines()[0].strip() if response.strip() else ""
            )
            return re.search(r"\byes\b", first_line, re.IGNORECASE) is not None
        except Exception:
            if attempt == _MAX_LLM_RETRIES - 1:
                raise
    return False


def dedupe_doc_ids(doc_ids: list[str]) -> list[str]:
    """Deduplicate document IDs preserving order."""
    seen: set[str] = set()
    result: list[str] = []
    for did in doc_ids:
        if did not in seen:
            seen.add(did)
            result.append(did)
    return result


def evaluate_answer_correctness(
    question: str,
    gold_answer: str,
    candidate_answer: str,
) -> tuple[bool | None, str]:
    """Evaluate whether the candidate answer is aligned with the gold answer.

    Uses a wholistic LLM evaluation rather than requiring all individual facts
    to match. Returns (is_aligned, reason). is_aligned is None on failure.
    """
    prompt = ANSWER_WHOLISTIC_EVALUATION_PROMPT.format(
        query=question,
        gold_answer=gold_answer,
        candidate_answer=candidate_answer,
    )

    for attempt in range(_MAX_LLM_RETRIES):
        try:
            llm = get_llm(tools=None, quiet=True)
            messages: list[Message] = [Message(role="user", content=prompt)]

            response = ""
            for chunk in llm.generate(messages):
                if isinstance(chunk, str):
                    response += chunk
        except Exception:
            continue

        response = response.strip()

        try:
            parsed = json.loads(extract_json_from_response(response))
        except Exception:
            continue

        if not isinstance(parsed, dict):
            continue

        aligned = parsed.get("aligned", "")
        reason = parsed.get("reason", "")
        if not isinstance(aligned, str):
            continue

        is_aligned = re.search(r"\byes\b", aligned, re.IGNORECASE) is not None
        return (is_aligned, reason if isinstance(reason, str) else "")

    return (None, "")


def score_answer(
    answer_row: dict,
    question_data: dict,
    original_question_data: dict,
) -> dict:
    """Score a single answer against its question data.

    Returns a dict with per-question metrics.
    """
    qid = answer_row["question_id"]
    answer_text = answer_row.get("answer")
    answer_doc_ids = answer_row.get("document_ids") or []
    expected_doc_ids = question_data.get("expected_doc_ids") or []
    answer_facts = question_data.get("answer_facts", [])
    question_type = original_question_data.get("question_type")
    gold_answer_updated = original_question_data.get(
        "gold_answer"
    ) != question_data.get("gold_answer")
    docs_updated = set(original_question_data.get("expected_doc_ids", [])) != set(
        question_data.get("expected_doc_ids", [])
    )
    question_corrected = gold_answer_updated or docs_updated

    deduped_doc_ids = dedupe_doc_ids(answer_doc_ids)

    expected_set = set(expected_doc_ids)
    answer_doc_set = set(deduped_doc_ids)

    # valid_doc_ids are docs classified as "valid" (relevant but not required)
    valid_doc_id_set = set(question_data.get("valid_doc_ids", []))

    # Document recall and extra docs — N/A when no expected docs
    if expected_set:
        correct_docs = answer_doc_set & expected_set
        document_recall_pct: float | None = len(correct_docs) / len(expected_set) * 100
        non_required = answer_doc_set - expected_set
        invalid_extra_docs: int | None = len(non_required - valid_doc_id_set)
    else:
        document_recall_pct = None
        invalid_extra_docs = None

    # Answer completeness (fact-level) and correctness (wholistic) in parallel
    gold_answer = question_data.get("gold_answer", "")
    question_text = question_data.get(
        "question", original_question_data.get("question", "")
    )

    completeness_pct = 0.0
    answer_correct = False
    correctness_reasoning = ""

    if answer_text:
        # Submit all LLM calls into one pool: individual facts + wholistic eval
        max_workers = max(len(answer_facts), 1) + (1 if gold_answer else 0)
        correctness_future = None

        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            fact_futures = [
                executor.submit(validate_single_fact, answer_text, statement)
                for statement in answer_facts
            ]

            if gold_answer:
                correctness_future = executor.submit(
                    evaluate_answer_correctness,
                    question_text,
                    gold_answer,
                    answer_text,
                )

            # Collect fact results
            if answer_facts:
                validated_count = 0
                fact_failed = False
                for future in as_completed(fact_futures):
                    try:
                        if future.result():
                            validated_count += 1
                    except Exception:
                        fact_failed = True

                if not fact_failed:
                    validated_count = min(validated_count, len(answer_facts))
                    completeness_pct = validated_count / len(answer_facts) * 100
            else:
                completeness_pct = 100.0

            # Collect correctness result
            if correctness_future is not None:
                try:
                    correctness_result, correctness_reasoning = (
                        correctness_future.result()
                    )
                    answer_correct = (
                        correctness_result if correctness_result is not None else False
                    )
                except Exception:
                    answer_correct = False
            else:
                answer_correct = True

    return {
        "question_id": qid,
        "corrected": question_corrected,
        "question_type": question_type,
        "answer_correct": answer_correct,
        "correctness_reasoning": correctness_reasoning,
        "completeness_pct": round(completeness_pct, 2),
        "document_recall_pct": (
            round(document_recall_pct, 2) if document_recall_pct is not None else None
        ),
        "invalid_extra_docs": invalid_extra_docs,
    }


def compute_stats_for_group(results: list[dict]) -> dict[str, float | int]:
    """Compute average stats for a group of question results.

    Recall and extra_docs are only averaged over questions that have
    expected documents (non-None values). Questions without expected docs
    are excluded from those averages.
    """
    n = len(results)
    if n == 0:
        return {
            "count": 0,
            "average_correctness_pct": 0.0,
            "average_completeness_pct": 0.0,
            "combined_correctness_completeness_score": 0.0,
            "average_recall_pct": 0.0,
            "average_invalid_extra_docs": 0.0,
        }

    recall_values = [
        r["document_recall_pct"]
        for r in results
        if r["document_recall_pct"] is not None
    ]
    invalid_extra_values = [
        r["invalid_extra_docs"] for r in results if r["invalid_extra_docs"] is not None
    ]

    return {
        "count": n,
        "average_correctness_pct": round(
            sum(1 for r in results if r["answer_correct"]) / n * 100,
            2,
        ),
        "average_completeness_pct": round(
            sum(r["completeness_pct"] for r in results) / n,
            2,
        ),
        "combined_correctness_completeness_score": round(
            sum(r["completeness_pct"] if r["answer_correct"] else 0.0 for r in results)
            / n,
            2,
        ),
        "average_recall_pct": (
            round(
                sum(recall_values) / len(recall_values),
                2,
            )
            if recall_values
            else 0.0
        ),
        "average_invalid_extra_docs": (
            round(
                sum(invalid_extra_values) / len(invalid_extra_values),
                2,
            )
            if invalid_extra_values
            else 0.0
        ),
    }
