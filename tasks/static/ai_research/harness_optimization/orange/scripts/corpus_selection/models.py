"""Validated policy and decision contracts for author-side corpus selection."""

from __future__ import annotations

import hashlib
import json
import tomllib
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Policy(BaseModel):
    """Explicit authoring settings shared by mining, screening, and packaging."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    public_documents: int = Field(gt=0)
    evaluation_documents: int = Field(gt=0)
    seed: int
    lexical_candidates_per_question: int = Field(gt=0)
    chunk_tokens: int = Field(gt=0)
    chunk_overlap: int = Field(ge=0)
    embedding_model: str
    embedding_dimensions: int = Field(gt=0)
    embedding_batch_size: int = Field(gt=0)
    embedding_concurrency: int = Field(gt=0)
    embedding_tokens_per_minute: int = Field(gt=0)
    embedding_rate_retries: int = Field(ge=0)
    minimum_similarity: float = Field(ge=0, le=1)
    screen_model: str
    screen_reasoning: Literal["low", "medium", "high"]
    screen_nearest_questions: int = Field(gt=0)
    screen_documents_per_request: int = Field(gt=0)
    screen_concurrency: int = Field(gt=0)
    screen_pending_batches: int = Field(gt=0)
    screen_tokens_per_minute: int = Field(gt=0)
    screen_output_token_reserve: int = Field(gt=0)
    screen_rate_retries: int = Field(ge=0)
    request_timeout_seconds: int = Field(gt=0)
    output_retries: int = Field(ge=0)

    @model_validator(mode="after")
    def validate_relationships(self) -> Policy:
        """Reject a sample larger than evaluation or a nonadvancing chunk stride.

        Returns:
            This immutable policy after checking relationships between settings.
        """
        if self.public_documents >= self.evaluation_documents:
            raise ValueError("Public corpus must be smaller than evaluation")
        if self.chunk_overlap >= self.chunk_tokens:
            raise ValueError("Chunk overlap must be smaller than chunk size")
        if self.screen_pending_batches < self.screen_concurrency:
            raise ValueError("Screen prefetch capacity must cover all workers")
        return self


class Question(BaseModel):
    """Original question and unchanged answer metadata used only by authors."""

    question_id: str
    question: str
    question_type: str
    gold_answer: str
    answer_facts: list[str]
    expected_doc_ids: list[str]


class Source(BaseModel):
    """A complete normalized record; screening must never receive a truncation."""

    doc_id: str
    source_type: str
    title: str
    content: str


class Assessment(BaseModel):
    """A decision about one complete source and one supplied question."""

    model_config = ConfigDict(extra="forbid")
    question_id: str = Field(description="Exact supplied question ID.")
    verdict: Literal[
        "answer_bearing", "related_no_answer", "unrelated", "uncertain"
    ] = Field(
        description="answer_bearing: supplies any substantive answer fact or a valid alternative, even partially or jointly with other records; related_no_answer: semantically close but supplies none of the requested answer facts; unrelated: only generic or incidental overlap; uncertain: cannot confidently exclude answer support."
    )
    quote: str = Field(
        description="Exact excerpt from the supplied title or full content that best supports this decision; empty only for unrelated or uncertain."
    )
    reason: str = Field(
        description="Explain the topical connection and exactly which requested fact is absent, or which answer fact the document supplies. Preserve entity, time, scope and negation."
    )


class DocumentAssessment(BaseModel):
    """All requested question decisions for a single candidate document."""

    model_config = ConfigDict(extra="forbid")
    doc_id: str = Field(description="Exact candidate document ID.")
    assessments: list[Assessment] = Field(
        description="Exactly one decision for each question supplied for this document, including unrelated questions."
    )


class ScreeningOutput(BaseModel):
    """Structured decisions only; Python decides whether to retain a document."""

    model_config = ConfigDict(extra="forbid")
    documents: list[DocumentAssessment] = Field(
        description="Exactly one result for every supplied document, without omissions or duplicates."
    )


def load_policy(path: Path) -> Policy:
    """Read and validate the policy before any model calls or file installation.

    Args:
        path: Author-only TOML settings file.

    Returns:
        Immutable typed settings; invalid or missing fields raise validation errors.
    """
    return Policy.model_validate(tomllib.loads(path.read_text()))


def fingerprint(value: object) -> str:
    """Identify cached inputs using canonical JSON rather than process-local hashes.

    Args:
        value: JSON-serializable source, model settings, prompt, or decisions.

    Returns:
        SHA-256 used to prevent reuse across changed inputs.
    """
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()
