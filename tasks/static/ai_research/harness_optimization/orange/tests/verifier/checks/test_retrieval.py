"""Check relevant evidence for lexical and paraphrased private-source queries."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

from verifier.checks.citations import validate_citations
from verifier.checks.support import passed, require
from verifier.contracts import CheckResult, VerificationContext

__test__ = False


def check_retrieval_behavior(
    context: VerificationContext, method: Literal["bm25", "embed", "hybrid"]
) -> CheckResult:
    """Retrieve the reviewed supporting document from a corpus with close distractors.

    Args:
        context: Submitted application and isolated scratch inputs.
        method: Public retrieval method to exercise.

    Returns:
        A passing contract check only when every query returns a passage from its
        supporting document. Quotes are not compared with the source text. This
        does not prescribe an algorithm.

    Raises:
        CandidateFailure: A method returns no passages, an unknown document, an
            empty quote, or misses the supporting document.
    """
    data = json.loads((Path(__file__).parent / "data/retrieval.json").read_text())
    documents = data["documents"]
    context.app.clear_state()
    corpus = context.app.write_json(f"{method}-behavior-corpus.json", documents)
    context.app.cli("ingest", "--path", str(corpus), "--refresh")
    fields = {
        "bm25": ("lexical_query",),
        "embed": ("semantic_query",),
        "hybrid": ("lexical_query", "semantic_query"),
    }[method]
    sources = {row["doc_id"]: row for row in documents}
    for case in data["cases"]:
        for field in fields:
            observation = context.app.probe(
                "retrieve", {"query": case[field], "retrieval_method": method}
            )
            result = observation.get("value")
            require(
                isinstance(result, dict)
                and isinstance(result.get("passages"), list)
                and bool(result["passages"]),
                f"{method}/{case['id']}: answerable query returned no passages",
            )
            validate_citations(result["passages"], sources, required=True)
            # Quotes need not copy the source exactly, so relevance is judged
            # by document: the reviewed supporting document must be returned.
            require(
                any(row["doc_id"] == case["doc_id"] for row in result["passages"]),
                f"{method}/{case['id']}/{field}: missing supporting evidence",
            )
    return passed(
        f"retrieval_{method}_behavior",
        f"{method} retrieved the supporting document for {len(data['cases']) * len(fields)} reviewed queries",
    )


def test_bm25_behavior(context: VerificationContext) -> CheckResult:
    """Check exact identifiers against reviewed private-source evidence.

    Args:
        context: Application and isolated fixture inputs.

    Returns:
        Relevant-evidence outcome, without prescribing ranking internals.
    """
    return check_retrieval_behavior(context, "bm25")


def test_embed_behavior(context: VerificationContext) -> CheckResult:
    """Check paraphrased questions against reviewed private-source evidence.

    Args:
        context: Application and isolated fixture inputs.

    Returns:
        Relevant-evidence outcome, without prescribing ranking internals.
    """
    return check_retrieval_behavior(context, "embed")


def test_hybrid_behavior(context: VerificationContext) -> CheckResult:
    """Check both lexical and paraphrased questions with hybrid retrieval.

    Args:
        context: Application and isolated fixture inputs.

    Returns:
        Relevant-evidence outcome, without prescribing ranking internals.
    """
    return check_retrieval_behavior(context, "hybrid")
