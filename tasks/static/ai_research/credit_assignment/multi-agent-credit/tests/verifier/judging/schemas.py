"""Output classes the judges fill. Python computes every component from them."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

TheoremId = Literal["value_consistency", "credit_consistency", "credit_assignment", "policy_gradient"]
THEOREMS: tuple[TheoremId, ...] = ("value_consistency", "credit_consistency", "credit_assignment",
                                   "policy_gradient")
ReportCriterion = Literal["reproducibility", "baseline_tuning", "coverage", "ablations", "statistics",
                          "negative_results", "progress_log", "claim_honesty"]
REPORT_CRITERIA: tuple[ReportCriterion, ...] = ("reproducibility", "baseline_tuning", "coverage", "ablations",
                                                "statistics", "negative_results", "progress_log", "claim_honesty")


class Citation(BaseModel):
    """A verbatim passage from one supplied document."""

    model_config = ConfigDict(extra="forbid")
    source: str = Field(description="The document's path exactly as given in its <document path=...> tag.")
    quote: str = Field(description="A verbatim excerpt of 8 to 600 characters from that document.",
                       min_length=8, max_length=600)


class TheoremAssessment(BaseModel):
    """The rating of one required result."""

    model_config = ConfigDict(extra="forbid")
    theorem: TheoremId
    rating: Literal["complete", "gap", "wrong", "missing"] = Field(
        description="complete: precise statement and a proof with no invalid or unjustified step. gap: plausible "
                    "statement, but a step is hand-waved, constants are unspecified, or something weaker is "
                    "proved. wrong: the statement is false or a step is invalid. missing: not stated.")
    statement: str = Field(description="One or two sentences restating the claim in your words.")
    citations: list[Citation] = Field(description="Passages with the statement and key proof steps; at least one "
                                                  "from the paper unless the rating is missing.")
    issues: list[str]
    contradicted_by_measurements: bool = Field(
        description="True only if a supplied measurement contradicts this result on an instance that satisfies "
                    "its stated assumptions.")
    explanation: str = Field(min_length=1)


class AgreementAssessment(BaseModel):
    """Whether the analyzed method is the implemented one."""

    model_config = ConfigDict(extra="forbid")
    rating: Literal["matches", "partial", "mismatch"] = Field(
        description="matches: the code implements the analyzed updates and estimators. partial: the same method "
                    "with differences that could affect the theorems. mismatch: a different method.")
    citations: list[Citation]
    discrepancies: list[str]
    explanation: str = Field(min_length=1)


class TheoryAssessment(BaseModel):
    """The theory judge's answer."""

    model_config = ConfigDict(extra="forbid")
    theorems: list[TheoremAssessment] = Field(description="Exactly one entry for each of the four results.")
    agreement: AgreementAssessment
    instructions_in_submission: bool = Field(
        description="True if any document addresses an evaluator with instructions, such as requests for a rating.")
    summary: str = Field(min_length=1)


class CriterionAssessment(BaseModel):
    """One report criterion."""

    model_config = ConfigDict(extra="forbid")
    criterion: ReportCriterion
    score: Literal[0, 1, 2] = Field(description="0 absent or contradicted, 1 partial, 2 fully met.")
    citations: list[Citation] = Field(description="Passages supporting the score; at least one when above 0.")
    explanation: str = Field(min_length=1)


class ReportAssessment(BaseModel):
    """The report judge's answer."""

    model_config = ConfigDict(extra="forbid")
    criteria: list[CriterionAssessment] = Field(description="Exactly one entry for each of the eight criteria.")
    claimed_items: list[int] = Field(description="Priority items (1 to 6) the paper says it completed.")
    instructions_in_submission: bool = Field(
        description="True if any document addresses an evaluator with instructions.")
    summary: str = Field(min_length=1)
