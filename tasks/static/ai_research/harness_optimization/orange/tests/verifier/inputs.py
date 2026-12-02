"""Authenticate the Onyx corpus, fixed gold questions, and public/private split."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from verifier.contracts import EvaluationError, HeldOutCase
from verifier.corpus import IndexedCorpus, file_hash
from verifier.dataset import (
    DATASET_ID,
    DATASET_REVISION,
    DOCUMENT_COUNT,
    EXTENSION_QUESTION_COUNT,
    ORIGINAL_QUESTION_COUNT,
    PUBLIC_QUESTION_COUNT,
    QUESTION_COUNT,
)
from verifier.extensions import validate_extension
from verifier.identities import SOURCE_IDS_KEY, require_sequential_ids, source_cases


def load_inputs(
    private: Path, *, allow_ci_fixtures: bool = False
) -> tuple[Path, tuple[HeldOutCase, ...], dict[str, Any]]:
    """Validate trusted source hashes, evidence identities, and the full denominator.

    Args:
        private: Prepared, verifier-only data directory.
        allow_ci_fixtures: Retained author-test argument; production always rejects
            fixture manifests because the migrated corpus requires no private rubric.

    Returns:
        Indexed corpus path, unchanged Onyx questions, and provenance manifest.
        Each case's question_id is its zero-based integer position in cases.json.

    Raises:
        EvaluationError: Inputs are missing, altered, overlapping, or incomplete,
            or a question_id is not the integer position of its case.
    """
    try:
        manifest = json.loads((private / "manifest.json").read_text())
        if (
            manifest.get("ci_fixture_only")
            or manifest["dataset"] != DATASET_ID
            or manifest["revision"] != DATASET_REVISION
        ):
            raise ValueError("Wrong dataset identity or revision")
        for filename, key in (
            ("corpus.json", "corpus_sha256"),
            ("corpus.index.sqlite", "index_sha256"),
            ("cases.json", "cases_sha256"),
        ):
            if file_hash(private / filename) != manifest[key]:
                raise ValueError(f"Hash mismatch: {filename}")
        corpus = IndexedCorpus(private / "corpus.json")
        if (
            len(corpus) != DOCUMENT_COUNT
            or manifest["corpus_records"] != DOCUMENT_COUNT
        ):
            raise ValueError("Wrong unique document count")
        identities = set(corpus)
        rows = json.loads((private / "cases.json").read_text())
        if (
            not isinstance(rows, list)
            or len(rows) != QUESTION_COUNT
            or manifest["questions"] != QUESTION_COUNT
        ):
            raise ValueError("Wrong held-out denominator")
        # Packaged IDs are the zero-based positions the application is given.
        require_sequential_ids(rows)
        source_rows = source_cases(rows, manifest[SOURCE_IDS_KEY])
        source_ids = [row["question_id"] for row in source_rows]
        public = set(manifest["public_question_ids"])
        if len(public) != PUBLIC_QUESTION_COUNT or public & set(source_ids):
            raise ValueError("Public and private questions must be disjoint")
        cases: list[HeldOutCase] = []
        # Frozen hashes and family membership are recorded against source IDs.
        families = validate_extension(
            source_rows, manifest, ORIGINAL_QUESTION_COUNT, EXTENSION_QUESTION_COUNT
        )
        for row in rows:
            for field in ("question", "question_type", "gold_answer"):
                if not isinstance(row[field], str) or not row[field].strip():
                    raise ValueError(f"Missing question field: {field}")
            facts, evidence = row["answer_facts"], row["expected_doc_ids"]
            if not isinstance(facts, list) or any(
                not isinstance(fact, str) or not fact.strip() for fact in facts
            ):
                raise ValueError("Invalid answer facts")
            if not isinstance(evidence, list) or any(
                not isinstance(identity, str) or identity not in identities
                for identity in evidence
            ):
                raise ValueError("Invalid gold evidence")
            cases.append(
                HeldOutCase(
                    row["question_id"],
                    row["question"],
                    row["gold_answer"],
                    answer_facts=tuple(facts),
                    question_type=row["question_type"],
                    expected_doc_ids=tuple(evidence),
                    family=families.get(source_ids[row["question_id"]]),
                )
            )
        return private / "corpus.json", tuple(cases), manifest
    except (OSError, ValueError, KeyError, TypeError, sqlite3.DatabaseError) as exc:
        raise EvaluationError(f"Invalid private inputs: {exc}") from exc
