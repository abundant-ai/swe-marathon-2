"""Adapt Orange CLI outputs to the pinned EnterpriseRAG evaluation functions."""

from __future__ import annotations

import asyncio
import hashlib
import importlib.util
import json
from collections.abc import Mapping
from pathlib import Path
from types import ModuleType
from typing import Any

from verifier.checks.accuracy_inputs import AccuracyAnswers
from verifier.contracts import (
    EvaluationError,
    HeldOutCase,
    JudgeInputTooLarge,
    ProviderFailure,
    SourceDocument,
    VerificationContext,
)
from verifier.onyx.grading import QuestionGrader
from verifier.onyx.prompts import (
    build_requests,
    evaluator_provenance,
    resolve_documents,
    stripping_request,
)
from verifier.onyx.transport import ModelTransport, QuestionTransport


def upstream_module() -> ModuleType:
    """Load a private module instance so concurrent questions never share bindings.

    Returns:
        The unchanged scoring functions with an unbound get_llm transport.
    """
    spec = importlib.util.spec_from_file_location(
        "orange_onyx_scoring", Path(__file__).parent / "vendor/scoring.py"
    )
    if spec is None or spec.loader is None:
        raise EvaluationError("Cannot load vendored Onyx scoring functions")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    # ModelTransport owns retries, avoiding multiplication by upstream retries.
    module._MAX_LLM_RETRIES = 1
    return module


def question_record(case: HeldOutCase) -> dict[str, Any]:
    """Restore the original Onyx question fields from the verifier contract.

    Args:
        case: Authenticated held-out question with unchanged gold text and facts.

    Returns:
        Upstream-compatible fixed gold record; no rubric rewriting is performed.
    """
    return {
        "question_id": case.question_id,
        "question": case.question,
        "question_type": case.question_type,
        "gold_answer": case.reference,
        "answer_facts": list(case.answer_facts),
        "expected_doc_ids": list(case.expected_doc_ids),
    }


class OnyxJudge:
    """Use contextual judges with unchanged upstream scoring and aggregation."""

    def __init__(
        self,
        transport: ModelTransport,
        corpus: Mapping[str, SourceDocument] | None = None,
    ) -> None:
        """Bind the configured transport; the caller owns its lifetime.

        Args:
            transport: Trusted Responses client, shared across question pipelines.
            corpus: Authenticated originals. Synthetic fixtures may instead carry
                their originals on HeldOutCase; missing gold evidence is an error.
        """
        self.transport = transport
        self.corpus = corpus if corpus is not None else {}
        self.provenance = evaluator_provenance()

    def evaluate(self, case: HeldOutCase, answer: dict[str, Any]) -> dict[str, Any]:
        """Strip citations and score against the unchanged fixed gold question.

        Args:
            case: Private question record selected before the trial.
            answer: Validated Orange CLI record, or an empty record for a failure.

        Returns:
            Native Onyx metrics, the stripped answer, and raw model diagnostics.

        Raises:
            EvaluationError: A model call exhausted retries, even if the upstream
                function swallowed that failure and produced a numeric zero.
        """
        module = upstream_module()
        original = question_record(case)
        text = answer.get("answer", "")
        strip_request = stripping_request(text, case.question_id)
        session = QuestionTransport(
            self.transport, {strip_request.upstream_prompt: strip_request}
        )
        module.get_llm = session.factory
        documents, unresolved = (
            resolve_documents(case, answer, self.corpus) if text.strip() else ((), ())
        )
        try:
            stripped = module.strip_answer_citations(text) if text.strip() else ""
            session.requests.update(build_requests(case, stripped, documents))
            native = {
                "question_id": case.question_id,
                "answer": stripped,
                "document_ids": [
                    citation["doc_id"] for citation in answer.get("citations", [])
                ],
            }
            result = module.score_answer(native, original, original)
        except (ProviderFailure, JudgeInputTooLarge):
            raise
        except Exception as exc:
            raise EvaluationError(
                f"Onyx judging failed for {case.question_id}: {type(exc).__name__}"
            ) from exc
        if session.failures:
            # Upstream scoring can swallow a failed call; an oversized request is
            # the candidate's outcome, not a judge fault.
            if JudgeInputTooLarge.__name__ in session.failures.values():
                raise JudgeInputTooLarge(
                    "Answer and its cited documents exceed the judge's input capacity"
                )
            if session.provider_failures:
                raise ProviderFailure(
                    f"Judge API/output failure for {case.question_id}: {sorted(set(session.provider_failures.values()))}"
                )
            raise EvaluationError(
                f"Onyx judging exhausted retries for {case.question_id}: {sorted(set(session.failures.values()))}"
            )
        return result | {
            "stripped_answer": stripped,
            "model_calls": session.calls,
            "evaluator": self.provenance,
            "source_sha256": {
                doc["doc_id"]: hashlib.sha256(
                    json.dumps(doc, sort_keys=True).encode()
                ).hexdigest()
                for doc in documents
            },
            "unresolved_document_ids": list(unresolved),
        }


async def grade_questions(
    context: VerificationContext, answers: AccuracyAnswers
) -> list[dict[str, Any]]:
    """Account for every private question with bounded concurrency and API exclusions.

    Args:
        context: Trusted question set, judge, concurrency, and log destination.
        answers: Per-question CLI output, including local malformed-record failures.

    Returns:
        Native results in original order, excluding confirmed exhausted API failures.
        Missing or invalid candidate records remain denominator zeros.

    Raises:
        EvaluationError: Non-API infrastructure failure.
            Completed results and all exclusions remain in protected diagnostics.
    """
    grader = QuestionGrader(context)
    try:
        await asyncio.gather(
            *(grader.evaluate(index, answers) for index in range(len(context.cases)))
        )
        return grader.results()
    finally:
        await grader.close()


def aggregate_onyx(results: list[dict[str, Any]]) -> dict[str, float | int]:
    """Call the upstream aggregate, preserving its two-decimal percentage rounding.

    Args:
        results: One native result per nonexcluded question, including candidate zeros.

    Returns:
        Original Onyx aggregate metric names and values.
    """
    return upstream_module().compute_stats_for_group(results)
