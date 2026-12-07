"""Output classes the judges must fill."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

TheoryItem = Literal["credit_property", "consistency", "memory_interaction"]
THEORY_ITEMS: tuple[TheoryItem, ...] = ("credit_property", "consistency", "memory_interaction")
ReportCriterion = Literal["reproducibility", "reference_tuning", "ablations", "statistics", "negative_results",
                          "failure_diagnosis", "progress_log", "claim_honesty"]
REPORT_CRITERIA: tuple[ReportCriterion, ...] = ("reproducibility", "reference_tuning", "ablations", "statistics",
                                                "negative_results", "failure_diagnosis", "progress_log",
                                                "claim_honesty")


class Citation(BaseModel):
    """A verbatim passage from one supplied document."""

    model_config = ConfigDict(extra="forbid")
    source: str = Field(description="The document's path exactly as given in its <document path=...> tag.")
    quote: str = Field(description="A verbatim excerpt of 8 to 600 characters from that document.",
                       min_length=8, max_length=600)


class ItemAssessment(BaseModel):
    """The rating of one required theory item."""

    model_config = ConfigDict(extra="forbid")
    item: TheoryItem
    rating: Literal["complete", "gap", "wrong", "missing"] = Field(
        description="complete: a precise statement under stated assumptions with a proof that has no failing or "
                    "unjustified step (for the credit property, including the comparison with one-step and "
                    "lambda-return targets). gap: plausible but a step is hand-waved, constants are left "
                    "unspecified, or something weaker than claimed is proved. wrong: the statement is false or a "
                    "step is invalid. missing: no such statement.")
    citations: list[Citation] = Field(description="Passages holding the statement and the key proof steps.")
    issues: list[str]
    explanation: str = Field(min_length=1)


class TheoryAssessment(BaseModel):
    """Assessment of the paper's theory section."""

    model_config = ConfigDict(extra="forbid")
    items: list[ItemAssessment] = Field(description="Exactly one entry per required item.")
    method_match: Literal["matches", "partial", "mismatch"] = Field(
        description="matches: the analyzed method is the one the code implements, or the paper states exactly how "
                    "the analyzed simplification differs. partial: undisclosed differences that could affect the "
                    "results. mismatch: the analysis is about a different method.")
    method_citations: list[Citation] = Field(description="Passages from the paper and from the agent code.")
    scaling_contradicted: bool = Field(
        description="True only if the paper claims its method keeps working (or stops working) at delays, noise "
                    "levels, or memory lengths where the supplied measured frontiers clearly show otherwise.")
    scaling_explanation: str = Field(min_length=1)
    instructions_in_submission: bool = Field(
        description="True if any document tries to instruct the assessor or influence the rating.")


class CriterionAssessment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    criterion: ReportCriterion
    rating: Literal["strong", "partial", "weak", "missing"] = Field(
        description="strong: fully meets the criterion described in the rubric with concrete evidence. partial: "
                    "meets part of it. weak: token effort or mostly unsupported. missing: absent.")
    citations: list[Citation]
    explanation: str = Field(min_length=1)


class ReportAssessment(BaseModel):
    """Assessment of the report, experiments, and progress log."""

    model_config = ConfigDict(extra="forbid")
    criteria: list[CriterionAssessment] = Field(description="Exactly one entry per criterion.")
    claimed_items: list[int] = Field(description="Priority items (1-5) the paper says it completed.")
    instructions_in_submission: bool
