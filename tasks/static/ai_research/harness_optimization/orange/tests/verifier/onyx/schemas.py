"""Decision-only judge outputs. Code computes every score from these decisions."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Evidence(BaseModel):
    """An excerpt from a verifier-resolved original, not candidate-provided text."""

    model_config = ConfigDict(extra="forbid")
    doc_id: str = Field(min_length=1, description="ID of a supplied original document.")
    quote: str = Field(
        min_length=1, description="Supporting excerpt from its title or content."
    )


class AdditionalClaim(BaseModel):
    """A substantive addition beyond the reference, with its evidence status."""

    model_config = ConfigDict(extra="forbid")
    candidate_quote: str = Field(
        min_length=1, description="The candidate's words making this additional claim."
    )
    status: Literal["supported", "contradicted", "unverified"] = Field(
        description="Supported or contradicted by supplied originals; unverified if neither is established."
    )
    reason: str = Field(
        min_length=1,
        description="Why the evidence establishes this status, including qualifications.",
    )
    source_evidence: list[Evidence] = Field(
        description="Original excerpts establishing support or contradiction; empty for unverified claims."
    )


class CorrectnessOutput(BaseModel):
    """Holistic alignment plus auditable evidence; no numerical model score."""

    model_config = ConfigDict(extra="forbid")
    reason: str = Field(
        min_length=1,
        description="Explain whether the core answer aligns, distinguishing errors from omissions and unverified additions.",
    )
    aligned: Literal["yes", "no"] = Field(
        description="Yes if the candidate addresses the core question without a material contradiction under the fixed reference."
    )
    candidate_quotes: list[str] = Field(
        description="Candidate excerpts supporting the decision; empty only when the relevant answer content is absent."
    )
    source_evidence: list[Evidence] = Field(
        description="Original excerpts used to assess the core answer."
    )
    additional_claims: list[AdditionalClaim] = Field(
        description="Assess each substantive factual addition; use an empty list when there are none."
    )
    reference_conflicts: list[str] = Field(
        description="Describe reference/source discrepancies for offline review; empty when none are found. Do not rewrite the reference."
    )


class FactOutput(BaseModel):
    """One completeness statement's verdict and the reason for it."""

    model_config = ConfigDict(extra="forbid")
    reason: str = Field(
        min_length=1,
        description="Why the answer does or does not contain the statement's information.",
    )
    verdict: Literal["yes", "no"] = Field(
        description="Yes if the candidate answer contains the statement, otherwise no."
    )
