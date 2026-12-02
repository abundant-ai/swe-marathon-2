"""Typed source evidence and review records for private multi-hop questions."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Family = Literal[
    "dependent_chains",
    "branching_decisions",
    "temporal_versions",
    "bounded_aggregation",
    "remediation_outcomes",
]


class Evidence(BaseModel):
    """An exact supporting quotation from an identified original."""

    doc_id: str
    quote: str = Field(
        description="Exact nonempty original title/content excerpt; never reconstruct or normalize it."
    )


class Fact(BaseModel):
    """One atomic reference fact and the source passages that establish it."""

    fact: str
    evidence: list[Evidence]


class Transition(BaseModel):
    """A source-supported bridge from one record to another."""

    from_doc: str
    to_doc: str
    discovered_identifier: str = Field(
        description="Incident, ticket, release, account, or explicit relational identifier discovered in the first document."
    )
    from_quote: str
    to_quote: str
    relation: str = Field(
        description="Why these refer to the same scoped event or dependency; shared terminology alone is insufficient."
    )


class Necessity(BaseModel):
    """A fact or bridge that loses support if this source is removed."""

    doc_id: str
    unsupported_fact_indices: list[int]
    broken_transition_indices: list[int]
    explanation: str


class Calculation(BaseModel):
    """An auditable numerical derivation rather than a model-generated total."""

    expression: str = Field(
        description="Arithmetic expression using only numeric literals, parentheses, + - * /; no variables or function calls."
    )
    result: float
    units: str
    evidence: list[Evidence]
    rounding_tolerance: float


class Draft(BaseModel):
    """Source-backed candidate before independent review and admission."""

    model_config = ConfigDict(extra="forbid")
    question: str
    gold_answer: str
    facts: list[Fact]
    transitions: list[Transition]
    necessary_sources: list[Necessity]
    calculations: list[Calculation]
    population_definition: str = Field(
        description="For aggregation: the closed population, authoritative membership evidence, deduplication keys, and exclusions. Otherwise explain why no exhaustive population claim is made."
    )
    scope_and_alternatives: str
    why_not_one_source: str
    context_evidence: list[Evidence] = Field(
        default_factory=list,
        description="Exact supporting passages for optional reference context or alternative policies. These sources do not count toward the four necessary documents or the dependent evidence graph.",
    )


class ReviewDecision(BaseModel):
    """Independent source-quality review; solver performance is never an input."""

    passed: bool
    supported_fact_indices: list[int]
    valid_transition_indices: list[int]
    necessary_doc_ids: list[str]
    single_source_suffices: bool
    dependent_retrieval: bool
    complete_population: bool
    ambiguous_or_conflicting: bool = Field(
        description="True when the question scope or gold answer has an unresolved ambiguity or contradiction. A source disagreement faithfully reported by a question asking about that disagreement is not itself an invalid gold answer; explain such discrepancies without setting this flag solely because the sources disagree."
    )
    problems: list[str]
    explanation: str
