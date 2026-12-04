"""Audit every saved local judgment without asking another model to recompute it.

Checks transport fidelity, prompt inputs, fact coverage, score arithmetic, and
quote provenance. These checks do not prove the semantic verdicts are correct;
the review records retain the evidence needed to assess those decisions.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections import Counter
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from task_paths import TASK_ROOT

sys.path[:0] = [
    str(TASK_ROOT / "tests"),
    str(TASK_ROOT / "environment/resources"),
    str(TASK_ROOT / "environment/broker"),
]
from verifier.contracts import HeldOutCase, SourceDocument
from verifier.corpus import IndexedCorpus
from verifier.onyx.prompts import build_requests, resolve_documents
from verifier.onyx.transport import CorrectnessOutput, FactOutput
from verifier.onyx.vendor.prompts import (
    ANSWER_CITATION_STRIPPING_PROMPT,
    ANSWER_WHOLISTIC_EVALUATION_PROMPT,
    INDIVIDUAL_FACT_VALIDATOR_PROMPT,
)
from verifier.onyx.vendor.scoring import _strip_dsid_references


class LegacyCorrectnessOutput(BaseModel):
    """Archived upstream wire schema, used only when auditing pre-context results."""

    reason: str
    aligned: Literal["yes", "no"]


class LegacyFactOutput(BaseModel):
    """Archived yes/no schema; old traces must not pretend to contain new evidence."""

    verdict: Literal["yes", "no"]


def without_citation_markers(text: str) -> str:
    """Remove this oracle's evidence markers to detect substantive text changes.

    Args:
        text: Original or stripped answer, including optional inline evidence IDs.

    Returns:
        Whitespace-normalized prose with only evidence markers and DSIDs removed.
        This comparison is an audit aid and never changes the scored answer.
    """
    text = re.sub(r"\[e\d+(?:,\s*e\d+)*\]", "", text)
    return " ".join(_strip_dsid_references(text).split())


def audit_question(
    case: dict[str, Any],
    answer: dict[str, Any],
    result: dict[str, Any],
    corpus: Mapping[str, SourceDocument],
) -> dict[str, Any]:
    """Reconstruct one question's inputs and metrics from the raw judge decisions.

    Args:
        case: Original private question, gold answer, facts, and source IDs.
        answer: Saved CLI answer, before citation stripping.
        result: Native result with every model call and structured response.
        corpus: Trusted original documents used only to validate quote provenance.

    Returns:
        Per-fact review material and explicit mechanical errors or semantic flags.
        A clean mechanical audit is not a claim of semantic correctness.
    """
    errors: list[str] = []
    flags: list[str] = []
    calls = result["model_calls"]
    raw = answer.get("answer", "")
    stripped = result["stripped_answer"]
    contextual = "evaluator" in result
    if contextual and raw.strip():
        heldout = HeldOutCase(
            case["question_id"],
            case["question"],
            case["gold_answer"],
            answer_facts=tuple(case["answer_facts"]),
            expected_doc_ids=tuple(case.get("expected_doc_ids", [])),
        )
        documents, _ = resolve_documents(heldout, answer, corpus)
        requests = build_requests(heldout, stripped, documents)
        for call in calls:
            if call["kind"] == "strip":
                continue
            request = requests.get(call.get("upstream_prompt", ""))
            if request is None or request.prompt != call["prompt"]:
                errors.append(
                    "Contextual prompt differs from the trusted rendered inputs"
                )
                continue
            schema = CorrectnessOutput if call["kind"] == "correctness" else FactOutput
            schema.model_validate(call["output"])
    expected_prompts: list[str] = []
    facts: list[dict[str, Any]] = []
    expected_correct = False
    expected_completeness = 0.0
    if raw.strip():
        prompt = ANSWER_CITATION_STRIPPING_PROMPT.format(answer_string=raw)
        expected_prompts.append(prompt)
        matches = [
            call
            for call in calls
            if call["kind"] == "strip"
            and call.get("upstream_prompt", call["prompt"]) == prompt
        ]
        if len(matches) != 1 or not isinstance(matches[0]["output"], str):
            errors.append("Expected exactly one text response for citation stripping")
        elif _strip_dsid_references(matches[0]["output"].strip() or raw) != stripped:
            errors.append("Scored answer differs from the recorded stripping response")
    if stripped:
        expected_correct = True
        if case["gold_answer"]:
            prompt = ANSWER_WHOLISTIC_EVALUATION_PROMPT.format(
                query=case["question"],
                gold_answer=case["gold_answer"],
                candidate_answer=stripped,
            )
            expected_prompts.append(prompt)
            matches = [
                call
                for call in calls
                if call["kind"] == "correctness"
                and call.get("upstream_prompt", call["prompt"]) == prompt
            ]
            if len(matches) != 1:
                errors.append(
                    "Expected exactly one correctness response for the rendered input"
                )
            else:
                schema = CorrectnessOutput if contextual else LegacyCorrectnessOutput
                decision = schema.model_validate(matches[0]["output"])
                expected_correct = decision.aligned == "yes"
                if decision.reason != result["correctness_reasoning"]:
                    errors.append(
                        "Published correctness reason differs from raw response"
                    )
        for index, statement in enumerate(case["answer_facts"]):
            prompt = INDIVIDUAL_FACT_VALIDATOR_PROMPT.format(
                answer=stripped, statement=statement
            )
            expected_prompts.append(prompt)
            matches = [
                call
                for call in calls
                if call["kind"] == "fact"
                and call.get("upstream_prompt", call["prompt"]) == prompt
            ]
            verdict = None
            if len(matches) != 1:
                errors.append(f"Fact {index} has {len(matches)} matching responses")
            else:
                schema = FactOutput if contextual else LegacyFactOutput
                verdict = schema.model_validate(matches[0]["output"]).verdict
            facts.append({"index": index, "statement": statement, "verdict": verdict})
            if verdict == "no" and statement.casefold() in stripped.casefold():
                flags.append(f"Fact {index} is present verbatim but was rejected")
        expected_completeness = (
            round(100 * sum(row["verdict"] == "yes" for row in facts) / len(facts), 2)
            if facts
            else 100.0
        )
    if Counter(
        call.get("upstream_prompt", call["prompt"]) for call in calls
    ) != Counter(expected_prompts):
        errors.append(
            "Raw call prompts differ from the complete expected prompt multiset"
        )
    if result["question_id"] != case["question_id"]:
        errors.append("Question identity changed")
    if result["answer_correct"] != expected_correct:
        errors.append("Correctness does not match the structured decision")
    if not math.isclose(
        result["completeness_pct"], expected_completeness, abs_tol=1e-8
    ):
        errors.append(
            "Completeness does not equal the proportion of yes fact decisions"
        )
    if raw.strip() != stripped.strip():
        flags.append("Citation stripping changed answer text; review the exact diff")
    substantive_change = without_citation_markers(raw) != without_citation_markers(
        stripped
    )
    if substantive_change:
        flags.append(
            "Citation stripping changed content beyond evidence markers or whitespace"
        )
    invalid_citations: list[int] = []
    originals: dict[str, dict[str, str]] = {}
    for index, citation in enumerate(answer.get("citations", [])):
        try:
            document = corpus[citation["doc_id"]]
        except KeyError:
            invalid_citations.append(index)
            continue
        originals[document["doc_id"]] = document
        quote = citation["quote"]
        if not quote or not any(
            quote in document[field] for field in ("title", "content")
        ):
            invalid_citations.append(index)
    if invalid_citations:
        flags.append(f"Citation provenance failed for indices {invalid_citations}")
    return {
        "question_id": case["question_id"],
        "question_type": case["question_type"],
        "question": case["question"],
        "gold_answer": case["gold_answer"],
        "candidate_answer": raw,
        "stripped_answer": stripped,
        "substantive_stripping_change": substantive_change,
        "correct": result["answer_correct"],
        "reason": result["correctness_reasoning"],
        "completeness_pct": result["completeness_pct"],
        "facts": facts,
        "citations": answer.get("citations", []),
        "cited_originals": list(originals.values()),
        "mechanical_errors": errors,
        "semantic_review_flags": flags,
    }


def audit(run: Path) -> dict[str, Any]:
    """Audit every saved result and independently recompute the aggregate reward.

    Args:
        run: Completed local diagnostic directory containing raw generation and judgments.

    Returns:
        Audit summary and all per-question review records, also saved beside the run.
    """
    cases = json.loads((run / "selected-cases.json").read_text())
    generated = json.loads((run / "verifier/generation.json").read_text())
    judgments = json.loads((run / "verifier/judgments.json").read_text())
    answers = {row["question_id"]: row for row in generated["answers"]}
    results = {row["cli_question_id"]: row for row in judgments["results"]}
    corpus = IndexedCorpus(TASK_ROOT / "tests/private/corpus.json")
    reviews = [
        audit_question(case, answers.get(index, {}), results[index], corpus)
        for index, case in enumerate(cases)
    ]
    overall = round(
        sum(row["completeness_pct"] if row["correct"] else 0 for row in reviews)
        / len(cases),
        2,
    )
    report_path = run / "verifier/report.json"
    published = json.loads(report_path.read_text()) if report_path.exists() else None
    published_reward = (
        published["result"]["metrics"]["reward"]
        if published and published["result"]
        else None
    )
    payload = {
        "questions_audited": len(reviews),
        "mechanical_errors": sum(len(row["mechanical_errors"]) for row in reviews),
        "questions_flagged_for_semantic_review": sum(
            bool(row["semantic_review_flags"]) for row in reviews
        ),
        "substantive_stripping_changes": sum(
            row["substantive_stripping_change"] for row in reviews
        ),
        "correctness_decisions": len(reviews),
        "fact_decisions": sum(len(row["facts"]) for row in reviews),
        "answer_generation_errors": generated["errors"],
        "judge_errors": judgments["errors"],
        "recomputed_overall_percent": overall,
        "published_reward": published_reward,
        "reward_matches": math.isclose(overall / 100, published_reward, abs_tol=1e-8)
        if published_reward is not None
        else None,
        "limitation": "Mechanical fidelity and quote provenance do not establish semantic judging accuracy.",
        "reviews": reviews,
    }
    (run / "judge-audit.json").write_text(json.dumps(payload, indent=2) + "\n")
    return payload


def main() -> None:
    """Write the complete audit and print its compact summary without private text."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    args = parser.parse_args()
    report = audit(args.run)
    print(
        json.dumps(
            {key: value for key, value in report.items() if key != "reviews"}, indent=2
        )
    )


if __name__ == "__main__":
    main()
