"""Retain evidence for author-reviewed exclusions without changing gold answers."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Sequence
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from corpus_selection.mining import read_source
from corpus_selection.models import Question, fingerprint


class ReviewedExclusion(BaseModel):
    """A source-scoped rejection that overrides a model's permissive screen."""

    model_config = ConfigDict(extra="forbid")
    source_sha256: str
    doc_id: str
    question_id: str
    question_sha256: str
    quotes: list[str] = Field(min_length=1)
    reason: str = Field(min_length=1)
    reviewer: str
    reviewed_at: str


def load_reviewed_exclusions(
    path: Path,
    db: sqlite3.Connection,
    corpus: Path,
    source_sha256: str,
    questions: Sequence[Question],
) -> list[ReviewedExclusion]:
    """Authenticate applicable exclusions before selection or materialization.

    Args:
        path: Maintained author review ledger, separate from raw model decisions.
        db: Mining cache with offsets into the full immutable source.
        corpus: Original corpus used for exact quotation validation.
        source_sha256: Already verified fingerprint of that corpus.
        questions: Unchanged questions and references for this source revision.

    Returns:
        Validated exclusions for this corpus, sorted by document ID. Records for
        other corpus revisions do not apply; changed question facts fail closed.

    Raises:
        ValueError: A review has duplicate IDs, changed question facts, or an
            evidence quotation absent from its original document.
    """
    reviews = [
        ReviewedExclusion.model_validate(row) for row in json.loads(path.read_text())
    ]
    active = [review for review in reviews if review.source_sha256 == source_sha256]
    by_question = {question.question_id: question for question in questions}
    if len({review.doc_id for review in active}) != len(active):
        raise ValueError("Duplicate reviewed document exclusions")
    for review in active:
        question = by_question.get(review.question_id)
        if (
            question is None
            or fingerprint(question.model_dump()) != review.question_sha256
        ):
            raise ValueError("Reviewed exclusion refers to changed question facts")
        document = read_source(db, corpus, review.doc_id)
        if any(not quote or quote not in document.content for quote in review.quotes):
            raise ValueError("Reviewed exclusion has unsupported source quotations")
    return sorted(active, key=lambda review: review.doc_id)
