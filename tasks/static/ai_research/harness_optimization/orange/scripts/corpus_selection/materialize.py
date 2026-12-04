"""Validate a screened plan and materialize raw corpora with fresh byte offsets."""

from __future__ import annotations

import json
import sqlite3
from collections import Counter
from collections.abc import Sequence
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from corpus_selection.mining import source_hash
from corpus_selection.models import (
    DocumentAssessment,
    Policy,
    Question,
    ScreeningOutput,
    Source,
    fingerprint,
)
from corpus_selection.reviewed import load_reviewed_exclusions
from corpus_selection.screening import Candidate, accepted, validate_assessments


class SelectedNegative(BaseModel):
    """Auditable association between a selected document and its screen."""

    model_config = ConfigDict(extra="forbid")
    doc_id: str
    primary_question: str
    similarity: float = Field(ge=0, le=1)
    assessed_questions: list[str]
    screen_key: str


class SelectionPlan(BaseModel):
    """Complete author-only release plan; no runtime input is installed partially."""

    model_config = ConfigDict(extra="forbid")
    version: int
    policy: Policy
    source_sha256: str
    questions_sha256: str
    screen_identity: str
    reviewed_exclusions_sha256: str
    public_doc_ids: list[str]
    evaluation_doc_ids: list[str]
    referenced_doc_ids: list[str]
    public_evidence_doc_ids: list[str]
    distractor_records: list[SelectedNegative]
    screening_scope: str
    questions_without_references: list[str]


def validate_plan(
    plan: SelectionPlan,
    questions: Sequence[Question],
    public_question_ids: set[str],
    source_ids: set[str],
) -> None:
    """Check exact sizes, evidence coverage, split nesting and screening coverage.

    Args:
        plan: Typed plan read from the completed author selection run.
        questions: All unchanged source questions in stable ID order.
        public_question_ids: Original IDs of the fixed public examples.
        source_ids: Unique IDs present in the immutable full corpus.

    Raises:
        ValueError: Any duplicate, omitted evidence, unknown ID, unreviewed fill,
            inappropriate public association, or changed question metadata appears.
    """
    evidence = {identity for q in questions for identity in q.expected_doc_ids}
    public_evidence = {
        identity
        for q in questions
        if q.question_id in public_question_ids
        for identity in q.expected_doc_ids
    }
    public, evaluation = set(plan.public_doc_ids), set(plan.evaluation_doc_ids)
    negatives = {row.doc_id for row in plan.distractor_records}
    checks = (
        plan.version == 1,
        len(public) == len(plan.public_doc_ids) == plan.policy.public_documents,
        len(evaluation)
        == len(plan.evaluation_doc_ids)
        == plan.policy.evaluation_documents,
        public <= evaluation <= source_ids,
        evidence <= evaluation,
        public_evidence <= public,
        public & evidence == public_evidence,
        set(plan.referenced_doc_ids) == evidence,
        len(plan.referenced_doc_ids) == len(evidence),
        set(plan.public_evidence_doc_ids) == public_evidence,
        len(plan.public_evidence_doc_ids) == len(public_evidence),
        len(negatives) == len(plan.distractor_records),
        negatives == evaluation - evidence,
        plan.questions_sha256 == fingerprint([q.model_dump() for q in questions]),
        set(plan.questions_without_references)
        == {q.question_id for q in questions if not q.expected_doc_ids},
    )
    if not all(checks):
        raise ValueError(
            "Invalid selection sizes, evidence, split, or source provenance"
        )
    all_questions = {q.question_id for q in questions}
    for row in plan.distractor_records:
        if (
            row.similarity < plan.policy.minimum_similarity
            or row.primary_question not in row.assessed_questions
            or len(row.assessed_questions) != len(set(row.assessed_questions))
            or len(row.assessed_questions) != plan.policy.screen_nearest_questions
            or not set(row.assessed_questions) <= all_questions
            or (
                row.doc_id in public and row.primary_question not in public_question_ids
            )
        ):
            raise ValueError(
                "A selected negative lacks the required semantic screening"
            )


def load_verified_plan(
    path: Path,
    corpus: Path,
    questions: Sequence[Question],
    public_question_ids: set[str],
) -> SelectionPlan:
    """Authenticate source bytes and require matching successful raw screen decisions.

    Args:
        path: Completed selection.json beside its calibration and SQLite ledger.
        corpus: Full normalized corpus from which raw subsets will be copied.
        questions: Fixed source question objects in sorted ID order.
        public_question_ids: Public split identifiers, fixed before mining.

    Returns:
        Complete plan accepted for materialization. No runtime files are changed.
    """
    plan = SelectionPlan.model_validate_json(path.read_text())
    if source_hash(corpus) != plan.source_sha256:
        raise ValueError("Selection was mined from a different corpus")
    with sqlite3.connect(corpus.with_suffix(".index.sqlite")) as source:
        identities = {row[0] for row in source.execute("SELECT doc_id FROM records")}
    validate_plan(plan, questions, public_question_ids, identities)
    calibration = json.loads(path.with_name("screen-calibration.json").read_text())
    if (
        calibration.get("passed") is not True
        or calibration.get("screen_identity") != plan.screen_identity
        or not calibration.get("cases")
        or not all(row.get("matches") is True for row in calibration["cases"])
    ):
        raise ValueError("A matching passing screen calibration is required")
    by_question = {question.question_id: question for question in questions}
    with (
        sqlite3.connect(
            path.with_name("mining.sqlite").resolve().as_uri() + "?mode=ro", uri=True
        ) as cache,
        sqlite3.connect(corpus.with_suffix(".index.sqlite")) as source,
        corpus.open("rb") as stream,
    ):
        reviews = load_reviewed_exclusions(
            Path(__file__).with_name("reviewed_exclusions.json"),
            cache,
            corpus,
            plan.source_sha256,
            questions,
        )
        if plan.reviewed_exclusions_sha256 != fingerprint(
            [review.model_dump() for review in reviews]
        ):
            raise ValueError("Selection predates the current reviewed exclusions")
        if {review.doc_id for review in reviews} & {
            row.doc_id for row in plan.distractor_records
        }:
            raise ValueError("A reviewed answer-bearing document reentered selection")
        for row in plan.distractor_records:
            if cache.execute(
                "SELECT 1 FROM disqualified WHERE doc_id=?", (row.doc_id,)
            ).fetchone():
                raise ValueError(
                    f"A previously unsafe document reentered the selection: {row.doc_id}"
                )
            offset, length = source.execute(
                "SELECT offset,length FROM records WHERE doc_id=?", (row.doc_id,)
            ).fetchone()
            stream.seek(offset)
            document = Source.model_validate_json(stream.read(length))
            candidate = Candidate(
                document,
                tuple(by_question[q] for q in row.assessed_questions),
                row.primary_question,
                row.similarity,
            )
            if (
                fingerprint(
                    {"screen": plan.screen_identity, "input": candidate.payload()}
                )
                != row.screen_key
            ):
                raise ValueError(f"Screen input fingerprint mismatch: {row.doc_id}")
            result = cache.execute(
                "SELECT result FROM screens WHERE key=?", (row.screen_key,)
            ).fetchone()
            if result is None:
                raise ValueError(f"Missing screen for {row.doc_id}")
            decision = DocumentAssessment.model_validate_json(result[0])
            validate_assessments((candidate,), ScreeningOutput(documents=[decision]))
            if (
                decision.doc_id != row.doc_id
                or {item.question_id for item in decision.assessments}
                != set(row.assessed_questions)
                or not accepted(decision, row.primary_question)
            ):
                raise ValueError(f"Rejected or incomplete screen for {row.doc_id}")
    return plan


def write_subset(
    corpus: Path, selected: set[str], destination: Path, *, indexed: bool
) -> dict[str, int]:
    """Copy original JSON records in source order and optionally rebuild offsets.

    Called only after plan validation. The destination is a staging path; this
    function never edits source bodies or creates candidate retrieval embeddings.

    Args:
        corpus: Immutable full corpus with authenticated byte-offset index.
        selected: Exact set of original IDs to retain.
        destination: New JSON array path, whose parent is created if necessary.
        indexed: Whether the trusted verifier also needs a byte-offset index.

    Returns:
        Counts by source type for the selected corpus.
    """
    destination.parent.mkdir(parents=True, exist_ok=True)
    index_path = destination.with_suffix(".index.sqlite")
    if index_path.exists() or destination.exists():
        raise ValueError("Subset staging destination must be new")
    target_index = sqlite3.connect(index_path) if indexed else None
    if target_index:
        target_index.execute(
            "CREATE TABLE records (doc_id TEXT PRIMARY KEY, ordinal INTEGER UNIQUE, offset INTEGER, length INTEGER, body_sha256 TEXT)"
        )
    counts: Counter[str] = Counter()
    copied = set()
    try:
        with (
            sqlite3.connect(corpus.with_suffix(".index.sqlite")) as source_index,
            corpus.open("rb") as source,
            destination.open("wb") as output,
        ):
            output.write(b"[\n")
            for identity, offset, length, body_hash in source_index.execute(
                "SELECT doc_id,offset,length,body_sha256 FROM records ORDER BY ordinal"
            ):
                if identity not in selected:
                    continue
                source.seek(offset)
                payload = source.read(length)
                record = json.loads(payload)
                if record["doc_id"] != identity:
                    raise ValueError("Source index and raw record disagree")
                if copied:
                    output.write(b",\n")
                if target_index:
                    target_index.execute(
                        "INSERT INTO records VALUES (?,?,?,?,?)",
                        (identity, len(copied), output.tell(), len(payload), body_hash),
                    )
                output.write(payload)
                copied.add(identity)
                counts[record["source_type"]] += 1
            output.write(b"\n]\n")
        if copied != selected:
            raise ValueError("Source is missing selected document IDs")
        if target_index:
            target_index.commit()
    finally:
        if target_index:
            target_index.close()
    return dict(sorted(counts.items()))
