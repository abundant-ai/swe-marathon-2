"""Guard question provenance and extension reporting against misleading results."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from multihop.evidence import arithmetic
from verifier.checks.test_retrieval import check_retrieval_behavior
from verifier.contracts import CandidateFailure, HeldOutCase, VerificationContext
from verifier.onyx.groups import group_metrics


@pytest.mark.parametrize(
    "expression", ["float('nan')", "1e309", "__import__('os')", "True", "2 ** 3"]
)
def test_calculation_rejects_nonliteral_or_nonfinite_values(expression: str) -> None:
    """Reject expressions that cannot provide a reproducible finite calculation.

    Args:
        expression: Unsafe or unsupported author-provided expression.
    """
    with pytest.raises(ValueError):
        arithmetic(expression)


def test_h100_calculation_is_reproducible() -> None:
    """Reproduce the source-backed throughput decrease rather than trust prose."""
    assert arithmetic("(4680 - 4460) / 4680 * 100") == pytest.approx(4.70085470085)


def native(identity: str, correct: bool, completeness: float) -> dict[str, Any]:
    """Construct the native aggregation fields without invoking an LLM.

    Args:
        identity: Stable case identity.
        correct: Upstream correctness decision.
        completeness: Accepted-fact percentage.

    Returns:
        Native scored record used by the production aggregation function.
    """
    return {
        "question_id": identity,
        "answer_correct": correct,
        "completeness_pct": completeness,
        "document_recall_pct": None,
        "invalid_extra_docs": None,
    }


def test_family_reports_keep_candidate_zeros_and_provider_exclusions_separate() -> None:
    """An omitted API outcome cannot silently appear as a candidate failure."""
    cases = [
        HeldOutCase("old", "q", "a"),
        HeldOutCase("new-pass", "q", "a", family="branching_decisions"),
        HeldOutCase("new-zero", "q", "a", family="branching_decisions"),
        HeldOutCase("new-api", "q", "a", family="branching_decisions"),
    ]
    metrics = group_metrics(
        cases,
        [
            native("old", True, 80),
            native("new-pass", True, 100),
            native("new-zero", False, 100),
        ],
    )
    assert metrics["original_quality_percent"] == 80
    assert metrics["extension_quality_percent"] == 50
    assert metrics["extension_assigned_questions"] == 3
    assert metrics["extension_scored_questions"] == 2
    assert metrics["extension_api_excluded_questions"] == 1
    assert metrics["family_branching_decisions_quality_percent"] == 50


class FixedRetrieval:
    """Fake adapter whose retrieve returns one chosen passage for every query."""

    def __init__(
        self, passage: Callable[[list[dict[str, Any]], dict[str, Any]], dict[str, str]]
    ) -> None:
        """Keep the rule that builds the returned passage.

        Args:
            passage: Builds one passage from the fixture records and the payload.
        """
        self.passage = passage
        self.records: list[dict[str, Any]] = []

    def clear_state(self) -> None:
        """Model the state reset without any side effects."""

    def write_json(self, name: str, records: list[dict[str, Any]]) -> str:
        """Retain the fixture records.

        Args:
            name: Unused fixture path.
            records: Reviewed corpus records.

        Returns:
            The supplied fixture name.
        """
        self.records = records
        return name

    def cli(self, *args: str) -> None:
        """Accept simulated ingestion arguments.

        Args:
            args: Unused CLI tokens.
        """

    def probe(self, operation: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Return the configured passage.

        Args:
            operation: Unused selected operation.
            payload: Retrieval request, used to find the matching case.

        Returns:
            One passage in the public retrieve shape.
        """
        return {"value": {"passages": [self.passage(self.records, payload)]}}


def retrieval_cases() -> list[dict[str, Any]]:
    """Load the reviewed retrieval cases used by the verifier.

    Returns:
        Case records with their supporting document IDs and queries.
    """
    return json.loads(
        (
            Path(__file__).parents[1] / "tests/verifier/checks/data/retrieval.json"
        ).read_text()
    )["cases"]


def supporting_document(payload: dict[str, Any]) -> str:
    """Find the supporting document for a retrieval query.

    Args:
        payload: Retrieval request carrying one case's lexical or semantic query.

    Returns:
        The reviewed supporting document ID.
    """
    return next(
        case["doc_id"]
        for case in retrieval_cases()
        if payload["query"] in (case["lexical_query"], case["semantic_query"])
    )


def test_passage_from_a_distractor_fails_each_method() -> None:
    """A real document that is not the supporting one fails the relevance check."""
    supporting = {case["doc_id"] for case in retrieval_cases()}

    def distractor(
        records: list[dict[str, Any]], payload: dict[str, Any]
    ) -> dict[str, str]:
        record = next(row for row in records if row["doc_id"] not in supporting)
        return {"doc_id": record["doc_id"], "quote": record["content"][:40]}

    context = cast(VerificationContext, SimpleNamespace(app=FixedRetrieval(distractor)))
    for method in ("bm25", "embed", "hybrid"):
        with pytest.raises(CandidateFailure, match="missing supporting evidence"):
            check_retrieval_behavior(context, method)


def test_paraphrased_quote_from_the_supporting_document_passes() -> None:
    """Quotes are not compared with the source text, so a paraphrase is accepted."""

    def paraphrase(
        records: list[dict[str, Any]], payload: dict[str, Any]
    ) -> dict[str, str]:
        return {
            "doc_id": supporting_document(payload),
            "quote": "In short, the team lowered the limit.",
        }

    context = cast(VerificationContext, SimpleNamespace(app=FixedRetrieval(paraphrase)))
    for method in ("bm25", "embed", "hybrid"):
        assert check_retrieval_behavior(context, method).status == "passed"


@pytest.mark.parametrize(
    ("doc_id", "quote"), [("unknown-document", "Some text."), (None, "  \n ")]
)
def test_unknown_document_or_empty_quote_fails(doc_id: str | None, quote: str) -> None:
    """Every passage must name a real document and carry some text.

    Args:
        doc_id: Cited document; None means the supporting document.
        quote: Quotation returned with it.
    """

    def passage(
        records: list[dict[str, Any]], payload: dict[str, Any]
    ) -> dict[str, str]:
        return {"doc_id": doc_id or supporting_document(payload), "quote": quote}

    context = cast(VerificationContext, SimpleNamespace(app=FixedRetrieval(passage)))
    with pytest.raises(CandidateFailure, match="unknown document|nonempty"):
        check_retrieval_behavior(context, "bm25")


def test_unranked_full_corpus_dump_and_below_top_k_fail() -> None:
    """Reject unranked corpus dumps and supporting documents ranked past TOP_K."""
    from verifier.checks.test_retrieval import TOP_K

    class MultiPassageRetrieval(FixedRetrieval):
        """Controlled retrieval double returning a list of passages per query."""

        def __init__(self, passages_fn: Any) -> None:
            """Bind a callable returning ordered passage dicts."""
            super().__init__(passages_fn)

        def probe(self, operation: str, payload: dict[str, Any]) -> dict[str, Any]:
            """Return all passages produced by the configured ranking double."""
            return {"value": {"passages": self.passage(self.records, payload)}}

    def forward_dump(
        records: list[dict[str, Any]], _payload: dict[str, Any]
    ) -> list[dict[str, str]]:
        return [{"doc_id": r["doc_id"], "quote": r["content"][:40]} for r in records]

    def reverse_dump(
        records: list[dict[str, Any]], _payload: dict[str, Any]
    ) -> list[dict[str, str]]:
        return [
            {"doc_id": r["doc_id"], "quote": r["content"][:40]}
            for r in reversed(records)
        ]

    def ranked_at(rank_index: int) -> Any:
        def build(
            records: list[dict[str, Any]], payload: dict[str, Any]
        ) -> list[dict[str, str]]:
            target_id = supporting_document(payload)
            target = next(r for r in records if r["doc_id"] == target_id)
            others = [r for r in records if r["doc_id"] != target_id]
            ordered = [*others[:rank_index], target, *others[rank_index:]]
            return [
                {"doc_id": r["doc_id"], "quote": r["content"][:40]} for r in ordered
            ]

        return build

    for bad in (forward_dump, reverse_dump, ranked_at(TOP_K)):
        context = cast(
            VerificationContext, SimpleNamespace(app=MultiPassageRetrieval(bad))
        )
        with pytest.raises(CandidateFailure, match=f"top {TOP_K}"):
            check_retrieval_behavior(context, "bm25")

    good_context = cast(
        VerificationContext,
        SimpleNamespace(app=MultiPassageRetrieval(ranked_at(TOP_K - 1))),
    )
    assert check_retrieval_behavior(good_context, "bm25").status == "passed"


@pytest.mark.parametrize(
    "defect",
    ["none", "original", "extension", "family", "corpus", "missing", "sources"],
)
def test_frozen_extension_integrity(defect: str) -> None:
    """Reject altered originals and incomplete extension metadata even after rehashing.

    Args:
        defect: Mutation applied after constructing a consistent miniature release.
    """
    from verifier.extensions import FAMILIES, record_hash, validate_extension

    original = [{"question_id": "old", "question": "Unchanged gold"}]
    extension = [
        {
            "question_id": f"new-{i}",
            "question_type": "multi_hop",
            "answer_facts": ["Atomic fact"],
            "expected_doc_ids": ["a", "b", "c", "d"],
        }
        for i in range(5)
    ]
    families = {
        row["question_id"]: family
        for row, family in zip(extension, sorted(FAMILIES), strict=True)
    }
    metadata = {
        "version": "dependent-retrieval-v1",
        "questions": 5,
        "original_cases_sha256": record_hash(original),
        "corpus_sha256": "unchanged",
        "files": {"cases.json": record_hash(extension)},
        "families": families,
        "family_counts": dict.fromkeys(FAMILIES, 1),
    }
    manifest = {"extension": metadata, "corpus_sha256": "unchanged"}
    if defect == "original":
        original[0]["question"] = "Modified gold"
    elif defect == "extension":
        extension[0]["answer_facts"] = ["Different fact"]
    elif defect == "family":
        families["new-0"] = "unknown"
    elif defect == "corpus":
        metadata["corpus_sha256"] = "changed"
    elif defect == "missing":
        families.pop("new-0")
    elif defect == "sources":
        extension[0]["expected_doc_ids"] = ["a"]
        metadata["files"]["cases.json"] = record_hash(extension)
    if defect == "none":
        assert validate_extension(original + extension, manifest, 1, 5) == families
    else:
        with pytest.raises(ValueError):
            validate_extension(original + extension, manifest, 1, 5)


def test_reference_compaction_preserves_every_exact_excerpt() -> None:
    """Merging citation entries must retain all quoted evidence without inventing text."""
    from multihop.evidence import compact_citations

    originals = {
        "a": {"title": "Source", "content": "alpha -- beta ---- gamma"},
        "b": {"title": "Other", "content": "delta"},
    }
    entries = [
        {"doc_id": "a", "quote": text} for text in ["alpha", "beta", "gamma", "pha"]
    ]
    entries += [{"doc_id": "b", "quote": "delta"}]
    combined = compact_citations(entries, originals, 3)
    assert len(combined) == 3
    assert all(
        any(
            old["doc_id"] == new["doc_id"] and old["quote"] in new["quote"]
            for new in combined
        )
        for old in entries
    )
    assert all(new["quote"] in originals[new["doc_id"]]["content"] for new in combined)
    with pytest.raises(ValueError, match="Distinct document fields"):
        compact_citations(entries, originals, 1)


@pytest.mark.parametrize(
    "defect", ["none", "three_necessary", "invented_quote", "only_context"]
)
def test_optional_reference_context_cannot_manufacture_difficulty(defect: str) -> None:
    """Alternative context must remain quoted but cannot replace necessary sources.

    Args:
        defect: Valid alternative evidence or a specific invalid admission attempt.
    """
    from multihop.evidence import source_ids, validate_draft
    from multihop.limits import EvidenceLimits
    from multihop.models import Draft, Evidence, Fact, Necessity, Transition

    documents = {
        str(i): {"title": "Record " + str(i), "content": "Fact " + str(i)}
        for i in range(5)
    }
    draft = Draft(
        question="Combine the four records.",
        gold_answer="Facts 0, 1, 2, 3.",
        facts=[
            Fact(
                fact="Fact " + str(i),
                evidence=[Evidence(doc_id=str(i), quote="Fact " + str(i))],
            )
            for i in range(4)
        ],
        transitions=[
            Transition(
                from_doc=str(i),
                to_doc=str(i + 1),
                discovered_identifier=str(i + 1),
                from_quote="Fact " + str(i),
                to_quote="Fact " + str(i + 1),
                relation="Reviewed dependency",
            )
            for i in range(3)
        ],
        necessary_sources=[
            Necessity(
                doc_id=str(i),
                unsupported_fact_indices=[i],
                broken_transition_indices=[],
                explanation="Required fact",
            )
            for i in range(4)
        ],
        calculations=[],
        population_definition="No population claim",
        scope_and_alternatives="Explicit sources",
        why_not_one_source="Separate required facts",
        context_evidence=[Evidence(doc_id="4", quote="Fact 4")],
    )
    # An alternative source can support the same required fact without becoming
    # independently indispensable; reviewer necessity remains a separate check.
    draft.facts[0].evidence.append(Evidence(doc_id="4", quote="Fact 4"))
    if defect == "three_necessary":
        draft.necessary_sources.pop()
    elif defect == "invented_quote":
        draft.context_evidence[0].quote = "Invented alternative"
    elif defect == "only_context":
        draft.facts[0].evidence = draft.facts[0].evidence[1:]
    if defect == "none":
        result = validate_draft(draft, documents, EvidenceLimits(20, 10))
        assert source_ids(draft) == ["0", "1", "2", "3", "4"]
        assert set(result["source_sha256"]) == set(documents)
    else:
        with pytest.raises(ValueError):
            validate_draft(draft, documents, EvidenceLimits(20, 10))


def test_initial_wave_coverage_excludes_later_dependent_searches() -> None:
    """Separate concurrent initial queries from searches informed by their results."""
    from multihop.compare import retrieval_summary

    events = [
        {
            "operation": "retrieve",
            "phase": "dispatch",
            "dispatch_id": "a",
            "time": 1,
            "payload": {"query": "customer incident", "retrieval_method": "hybrid"},
        },
        {
            "operation": "retrieve",
            "phase": "dispatch",
            "dispatch_id": "b",
            "time": 2,
            "payload": {"query": "customer release", "retrieval_method": "bm25"},
        },
        {
            "operation": "retrieve",
            "phase": "completed",
            "dispatch_id": "a",
            "time": 3,
            "payload": {"query": "customer incident", "retrieval_method": "hybrid"},
            "passages": [{"doc_id": "incident"}],
        },
        {
            "operation": "retrieve",
            "phase": "dispatch",
            "dispatch_id": "c",
            "time": 4,
            "payload": {"query": "newly discovered fix", "retrieval_method": "hybrid"},
        },
        {
            "operation": "retrieve",
            "phase": "completed",
            "dispatch_id": "b",
            "time": 5,
            "payload": {"query": "customer release", "retrieval_method": "bm25"},
            "passages": [{"doc_id": "release"}],
        },
        {
            "operation": "retrieve",
            "phase": "completed",
            "dispatch_id": "c",
            "time": 6,
            "payload": {"query": "newly discovered fix", "retrieval_method": "hybrid"},
            "passages": [{"doc_id": "fix"}],
        },
    ]
    result = retrieval_summary(events, {"incident", "release", "fix"})
    assert result["completed_retrievals"] == 3
    assert result["initial_wave_requests"] == 2
    assert result["initial_wave_expected_documents"] == ["incident", "release"]
    assert result["initial_wave_covers_reference_ids"] is False
    assert result["unretrieved_reference_ids"] == []
    assert retrieval_summary([], set())["initial_wave_covers_reference_ids"] is False


def test_witness_coverage_requires_evidence_not_just_source_ids() -> None:
    """Correct document IDs with irrelevant excerpts must not imply fact coverage."""
    from multihop.compare import witness_coverage

    facts = [
        {
            "fact": "The approved fix follows the incident.",
            "evidence": [
                {"doc_id": "incident", "quote": "Incident INC-5 caused the outage."},
                {"doc_id": "release", "quote": "Fix INC-5 is approved."},
            ],
        }
    ]
    passages = [
        {"doc_id": "incident", "quote": "Incident INC-5 caused the outage."},
        {"doc_id": "release", "quote": "The release owner is Ada."},
    ]
    partial = witness_coverage(passages, facts)
    assert partial["complete_fact_witnesses"] == 0
    assert partial["facts"][0]["available_witness_indices"] == [0]
    passages.append(
        {
            "doc_id": "release",
            "quote": "Decision: Fix INC-5 is approved. Proceed tomorrow.",
        }
    )
    assert witness_coverage(passages, facts)["all_annotated_witnesses_present"]
    assert not witness_coverage([], [])["all_annotated_witnesses_present"]
