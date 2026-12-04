"""Pure provenance, graph, calculation, and size checks before admission."""

from __future__ import annotations

import ast
import hashlib
import json
import math
import operator
from collections.abc import Mapping
from typing import Any

from multihop.limits import EvidenceLimits, inspect_evidence
from multihop.models import Draft, Evidence, ReviewDecision


def arithmetic(expression: str) -> float:
    """Evaluate literal arithmetic without executing author-provided Python.

    Args:
        expression: Numbers and +, -, *, / with parentheses.

    Returns:
        Numeric result; function calls, variables, powers, and booleans are rejected.
    """
    operations = {
        ast.Add: operator.add,
        ast.Sub: operator.sub,
        ast.Mult: operator.mul,
        ast.Div: operator.truediv,
    }

    def evaluate(node: ast.AST) -> float:
        """Evaluate an already parsed arithmetic node.

        Args:
            node: Restricted expression subtree.

        Returns:
            Finite-size literal arithmetic result.
        """
        if isinstance(node, ast.Constant) and type(node.value) in {int, float}:
            return float(node.value)
        if isinstance(node, ast.BinOp) and type(node.op) in operations:
            return operations[type(node.op)](evaluate(node.left), evaluate(node.right))
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            return evaluate(node.operand) * (-1 if isinstance(node.op, ast.USub) else 1)
        raise ValueError("Unsupported calculation expression")

    result = evaluate(ast.parse(expression, mode="eval").body)
    if not math.isfinite(result):
        raise ValueError("Calculation must produce a finite number")
    return result


def quote_exists(
    evidence: Evidence, documents: Mapping[str, Mapping[str, Any]]
) -> bool:
    """Check exact quotation provenance without semantic inference.

    Args:
        evidence: Document identity and purported exact excerpt.
        documents: Authenticated originals, never candidate copies.

    Returns:
        Whether the excerpt occurs verbatim in the original title or content.
    """
    source = documents.get(evidence.doc_id)
    return bool(
        source
        and evidence.quote.strip()
        and any(evidence.quote in source[field] for field in ("title", "content"))
    )


def citations(draft: Draft) -> list[dict[str, str]]:
    """Collect distinct quotations needed by reference facts and calculations.

    Args:
        draft: Private source-backed answer draft.

    Returns:
        Canonical CLI citation entries preserving first occurrence order.
    """
    entries = [item for fact in draft.facts for item in fact.evidence]
    entries += [
        item for calculation in draft.calculations for item in calculation.evidence
    ]
    entries += [
        Evidence(doc_id=step.from_doc, quote=step.from_quote)
        for step in draft.transitions
    ]
    entries += [
        Evidence(doc_id=step.to_doc, quote=step.to_quote) for step in draft.transitions
    ]
    entries += draft.context_evidence
    return [
        {"doc_id": identity, "quote": quote}
        for identity, quote in dict.fromkeys((row.doc_id, row.quote) for row in entries)
    ]


def source_ids(draft: Draft) -> list[str]:
    """List necessary originals followed by optional reference-context sources.

    Used when freezing a case so judges receive every cited original without
    counting optional context toward the dependent-retrieval admission rule.

    Args:
        draft: Reviewed private reference and its exact evidence mappings.

    Returns:
        Distinct source IDs in stable first-occurrence order.
    """
    return list(
        dict.fromkeys(
            [row.doc_id for row in draft.necessary_sources]
            + [row.doc_id for row in draft.context_evidence]
        )
    )


def validate_draft(
    draft: Draft, documents: Mapping[str, Mapping[str, Any]], limits: EvidenceLimits
) -> dict[str, Any]:
    """Reject mechanical provenance defects before semantic source review.

    Args:
        draft: Proposed private question with full evidence ledger.
        documents: Originals in the unchanged 50,000-document corpus.
        limits: Public citation limits from trusted task configuration.

    Returns:
        Counts and source hashes for the durable ledger.

    Raises:
        ValueError: Any source, graph, calculation, or budget check fails.
    """
    quotes = citations(draft)
    identities = {entry["doc_id"] for entry in quotes}
    necessary = {row.doc_id for row in draft.necessary_sources}
    if len(necessary) < 4 or len(draft.transitions) < 3 or not draft.facts:
        raise ValueError(
            "Need at least four sources, three transitions, and reference facts"
        )
    if any(not fact.evidence or not fact.fact.strip() for fact in draft.facts):
        raise ValueError("Every fact needs exact source evidence")
    for entry in quotes:
        if not quote_exists(Evidence(**entry), documents):
            raise ValueError(
                f"Invalid quotation in {entry['doc_id']}: {entry['quote'][:80]}"
            )
    required_evidence = {item.doc_id for fact in draft.facts for item in fact.evidence}
    required_evidence.update(
        item.doc_id
        for calculation in draft.calculations
        for item in calculation.evidence
    )
    if not required_evidence <= set(source_ids(draft)):
        raise ValueError("Fact and calculation evidence must use declared sources")
    if any(
        not {item.doc_id for item in fact.evidence} & necessary for fact in draft.facts
    ):
        raise ValueError("Every required fact needs evidence from a necessary source")
    graph: dict[str, set[str]] = {identity: set() for identity in necessary}
    for transition in draft.transitions:
        if transition.from_doc not in necessary or transition.to_doc not in necessary:
            raise ValueError("Evidence transitions must connect necessary sources")
        if transition.from_doc == transition.to_doc:
            raise ValueError("Self-links are not evidence transitions")
        graph[transition.from_doc].add(transition.to_doc)
        graph[transition.to_doc].add(transition.from_doc)
    visited, pending = set(), [next(iter(necessary))]
    while pending:
        current = pending.pop()
        if current not in visited:
            visited.add(current)
            pending.extend(graph[current] - visited)
    if visited != necessary:
        raise ValueError(
            "All necessary sources must belong to the connected evidence graph"
        )
    if identities != set(source_ids(draft)):
        raise ValueError(
            "Every cited source must be necessary or declared reference context"
        )
    if len(draft.necessary_sources) != len(necessary):
        raise ValueError("A source must have exactly one necessity record")
    for row in draft.necessary_sources:
        if not row.unsupported_fact_indices and not row.broken_transition_indices:
            raise ValueError("Source has no stated necessary contribution")
        if any(
            index not in range(len(draft.facts))
            for index in row.unsupported_fact_indices
        ):
            raise ValueError("Unknown fact in source necessity record")
        if any(
            index not in range(len(draft.transitions))
            for index in row.broken_transition_indices
        ):
            raise ValueError("Unknown transition in source necessity record")
    for calculation in draft.calculations:
        if (
            not math.isfinite(calculation.result)
            or not math.isfinite(calculation.rounding_tolerance)
            or calculation.rounding_tolerance < 0
            or abs(arithmetic(calculation.expression) - calculation.result)
            > calculation.rounding_tolerance
        ):
            raise ValueError("Calculation result does not match its expression")
    usage = inspect_evidence(
        {
            "answer": draft.gold_answer,
            "citations": canonical_citations(draft, documents, limits),
        },
        documents,
        limits,
    )
    if usage.violations:
        raise ValueError("; ".join(usage.violations))
    return {
        "usage": dict(usage.counts),
        "source_sha256": {
            identity: hashlib.sha256(
                json.dumps(
                    documents[identity], sort_keys=True, ensure_ascii=False
                ).encode()
            ).hexdigest()
            for identity in sorted(identities)
        },
    }


def canonical_citations(
    draft: Draft, documents: Mapping[str, Mapping[str, Any]], limits: EvidenceLimits
) -> list[dict[str, str]]:
    """Present every ledger excerpt within the public entry-count allowance.

    Args:
        draft: Full source ledger; its individual fact quotations are preserved.
        documents: Authoritative originals used for exact contiguous compaction.
        limits: Public count allowance; byte limits remain separately validated.

    Returns:
        Unchanged quotations when they fit, otherwise exact combined excerpts.
    """
    entries = citations(draft)
    return (
        compact_citations(entries, documents, limits.citation_entries)
        if len(entries) > limits.citation_entries
        else entries
    )


def validate_review(draft: Draft, review: ReviewDecision) -> None:
    """Require complete semantic review coverage before admitting a question.

    Args:
        draft: Mechanically validated candidate.
        review: Independent reviewer decisions on sources, not solver answers.

    Raises:
        ValueError: Missing coverage, unsupported facts, ambiguity, or easy retrieval.
    """
    if (
        not review.passed
        or review.problems
        or review.single_source_suffices
        or not review.dependent_retrieval
        or not review.complete_population
        or review.ambiguous_or_conflicting
        or sorted(review.supported_fact_indices) != list(range(len(draft.facts)))
        or sorted(review.valid_transition_indices)
        != list(range(len(draft.transitions)))
        or sorted(review.necessary_doc_ids)
        != sorted(row.doc_id for row in draft.necessary_sources)
    ):
        raise ValueError(
            "Source review did not establish admission: "
            + json.dumps(review.model_dump(), ensure_ascii=False)
        )


def compact_citations(
    entries: list[dict[str, str]],
    documents: Mapping[str, Mapping[str, Any]],
    maximum_entries: int,
) -> list[dict[str, str]]:
    """Combine source-adjacent excerpts while retaining every original quotation.

    Resolve each exact quotation to its original field, coalesce overlap, then
    merge the nearest pair within the same document field until the entry count
    fits. Every combined quotation is a contiguous slice of the original. This
    changes reference presentation, never reference facts or source text.

    Args:
        entries: Exact source quotations, already mechanically validated.
        documents: Authoritative originals keyed by document ID.
        maximum_entries: Public citation-count allowance.

    Returns:
        Source-backed citations covering every input excerpt. Callers must still
        check byte allowances and semantic adequacy; count compaction proves neither.

    Raises:
        ValueError: A quotation is invalid or distinct fields exceed the allowance.
    """
    groups: dict[tuple[str, str], list[tuple[int, int]]] = {}
    for entry in entries:
        source, quote = documents[entry["doc_id"]], entry["quote"]
        field = next(
            (name for name in ("title", "content") if quote and quote in source[name]),
            None,
        )
        if field is None:
            raise ValueError("Cannot compact an invalid quotation")
        start = source[field].index(quote)
        groups.setdefault((entry["doc_id"], field), []).append(
            (start, start + len(quote))
        )
    for key, spans in groups.items():
        merged: list[tuple[int, int]] = []
        for start, end in sorted(spans):
            if merged and start <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(merged[-1][1], end))
            else:
                merged.append((start, end))
        groups[key] = merged
    while sum(len(spans) for spans in groups.values()) > maximum_entries:
        options = [
            (spans[i + 1][0] - spans[i][1], key, i)
            for key, spans in groups.items()
            for i in range(len(spans) - 1)
        ]
        if not options:
            raise ValueError("Distinct document fields exceed citation allowance")
        _, key, index = min(options)
        spans = groups[key]
        spans[index : index + 2] = [(spans[index][0], spans[index + 1][1])]
    return [
        {"doc_id": identity, "quote": documents[identity][field][start:end]}
        for (identity, field), spans in groups.items()
        for start, end in spans
    ]
