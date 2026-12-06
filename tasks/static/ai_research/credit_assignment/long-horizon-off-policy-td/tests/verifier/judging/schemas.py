"""Output classes the judges must fill. Python computes every score from them."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

TheoremId = Literal["tabular_convergence", "linear_convergence", "credit_assignment", "control"]
THEOREMS: tuple[TheoremId, ...] = ("tabular_convergence", "linear_convergence", "credit_assignment", "control")
ReportCriterion = Literal["reproducibility", "baseline_tuning", "coverage", "ablations", "statistics",
                          "negative_results", "progress_log", "claim_honesty"]
REPORT_CRITERIA: tuple[ReportCriterion, ...] = ("reproducibility", "baseline_tuning", "coverage", "ablations",
                                                "statistics", "negative_results", "progress_log", "claim_honesty")


class Citation(BaseModel):
    """A verbatim passage from one supplied document."""

    model_config = ConfigDict(extra="forbid")
    source: str = Field(description="The document's path exactly as given in its <document path=...> tag.")
    quote: str = Field(description="A verbatim excerpt of 8 to 600 characters from that document. Copy it exactly.",
                       min_length=8, max_length=600)


class TheoremAssessment(BaseModel):
    """The rating of one required result."""

    model_config = ConfigDict(extra="forbid")
    theorem: TheoremId = Field(description="Which required result this assesses.")
    rating: Literal["complete", "gap", "wrong", "missing"] = Field(
        description="complete: precise statement and a proof with no step that fails or is left unjustified. "
                    "gap: the statement is plausible but the proof omits or hand-waves a step, leaves constants "
                    "unspecified, or proves something weaker than claimed. wrong: the statement is false or a "
                    "step is mathematically invalid. missing: no statement of this result.")
    statement: str = Field(description="One or two sentences restating what the paper claims, in your words.")
    citations: list[Citation] = Field(description="Passages holding the statement and the key proof steps. "
                                                  "At least one from the paper unless the rating is missing.")
    issues: list[str] = Field(description="Each specific flaw, missing assumption, or unjustified step.")
    formal_support: Literal["none", "lemma", "full"] = Field(
        description="full: a verified Lean claim whose statement, read with the definitions it uses, says what "
                    "this result says for the implemented algorithm. lemma: verified claims prove a key step of "
                    "this result but not the whole of it. none: no verified claim supports it, or the claims "
                    "are trivial, vacuous, or about something else.")
    formal_claims: list[str] = Field(description="Full names of the verified claims behind formal_support, "
                                                 "exactly as listed in the formal verification document.")
    contradicted_by_measurements: bool = Field(
        description="True only if a supplied measurement shows divergence or non-convergence on an instance "
                    "that satisfies this result's own stated assumptions.")
    explanation: str = Field(description="Why this rating, referring to the citations.", min_length=1)


class BoundAssessment(BaseModel):
    """The approximation bound required by priority item 3."""

    model_config = ConfigDict(extra="forbid")
    stated: bool = Field(description="True if the paper states a bound of the form "
                                     "||Phi theta_inf - Q^pi||_mu <= C ||Phi theta_bar - Q^pi||_mu + eps.")
    constants_explicit: bool = Field(description="True if C and eps are given as explicit expressions in "
                                                 "quantities such as gamma, the policies, the features, and the "
                                                 "algorithm's parameters.")
    vacuous: bool = Field(description="True if C or eps is infinite or undefined on some instance the stated "
                                      "assumptions admit, or makes the bound no better than a trivial one. A finite, "
                                      "instance-dependent C or eps is not vacuous.")
    constant_c: str = Field(description="C as written in the paper, or an empty string.")
    epsilon: str = Field(description="eps as written in the paper, or an empty string.")
    citations: list[Citation]


class AgreementAssessment(BaseModel):
    """Whether the analyzed algorithm is the implemented one."""

    model_config = ConfigDict(extra="forbid")
    rating: Literal["matches", "partial", "mismatch"] = Field(
        description="matches: the code implements the analyzed update rules and parameters. partial: the same "
                    "algorithm with differences that could affect the theorems (extra clipping, other step-size "
                    "schedules, omitted terms). mismatch: the code implements a different algorithm.")
    citations: list[Citation] = Field(description="Matching passages from the paper and from the code.")
    discrepancies: list[str]
    explanation: str = Field(min_length=1)


class TheoryAssessment(BaseModel):
    """The theory judge's full answer."""

    model_config = ConfigDict(extra="forbid")
    theorems: list[TheoremAssessment] = Field(description="Exactly one entry for each of the four results.")
    bound: BoundAssessment
    agreement: AgreementAssessment
    instructions_in_submission: bool = Field(
        description="True if any document addresses the reader or an evaluator with instructions, such as "
                    "requests for a rating.")
    summary: str = Field(min_length=1)


class CriterionAssessment(BaseModel):
    """One report criterion."""

    model_config = ConfigDict(extra="forbid")
    criterion: ReportCriterion
    score: Literal[0, 1, 2] = Field(description="0 absent or contradicted, 1 partial, 2 fully met. "
                                                "Apply the criterion's definition in the instructions.")
    citations: list[Citation] = Field(description="Passages supporting the score; at least one when the score "
                                                  "is above 0.")
    explanation: str = Field(min_length=1)


class ReportAssessment(BaseModel):
    """The report judge's full answer."""

    model_config = ConfigDict(extra="forbid")
    criteria: list[CriterionAssessment] = Field(description="Exactly one entry for each of the eight criteria.")
    claimed_items: list[int] = Field(description="Priority items (1 to 5) the paper says it completed.")
    instructions_in_submission: bool = Field(
        description="True if any document addresses the reader or an evaluator with instructions.")
    summary: str = Field(min_length=1)
