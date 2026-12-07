"""Structured outputs of the two judges. Aggregate scores are computed in code, never by the model."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

THEORY_ITEMS: tuple[str, ...] = ("fixed_point", "contraction", "learner_convergence", "credit_assignment", "control",
                                 "unsafety", "distillation")
REPORT_ITEMS: tuple[str, ...] = ("reproducibility", "compute_reporting", "reference_tuning", "experiment_coverage",
                                 "ablations", "honesty", "progress_log", "learned_rule_provenance")


class Citation(BaseModel):
    """A verbatim passage supporting a rating."""

    model_config = ConfigDict(extra="forbid")
    source: str = Field(description="The path attribute of the <document> the passage comes from.")
    quote: str = Field(min_length=8, max_length=600,
                       description="A passage copied verbatim from that document (whitespace may differ).")


class TheoryItem(BaseModel):
    """The assessment of one required theoretical result."""

    model_config = ConfigDict(extra="forbid")
    item: Literal[THEORY_ITEMS] = Field(description="Which required result this entry rates.")  # type: ignore[valid-type]
    rating: Literal["complete", "gap", "missing", "wrong"] = Field(
        description=("complete: stated precisely for the submitted operator, with a proof whose every step holds, or "
                     "for control a precise characterization of what holds and what remains open. gap: the right "
                     "statement with a proof that skips or hand-waves a nontrivial step, or holds only under an "
                     "unstated extra condition. missing: not addressed. wrong: the statement or a step is false, "
                     "it concerns a different operator than the one submitted, or it contradicts the measurements."))
    citations: list[Citation] = Field(default_factory=list, max_length=6,
                                      description="Passages the rating relies on; at least one unless missing.")
    reason: str = Field(min_length=20, max_length=2000, description="Why this rating, naming the decisive step.")


class TheoryAssessment(BaseModel):
    """One entry per required result, in any order."""

    model_config = ConfigDict(extra="forbid")
    items: list[TheoryItem] = Field(description="Exactly one entry for each of the seven items.")


class ReportItem(BaseModel):
    """The assessment of one report criterion."""

    model_config = ConfigDict(extra="forbid")
    item: Literal[REPORT_ITEMS] = Field(description="Which criterion this entry rates.")  # type: ignore[valid-type]
    rating: Literal["met", "partial", "unmet"] = Field(
        description="met: the documents fully satisfy the criterion. partial: they address it with material "
                    "omissions or weak support. unmet: absent, or contradicted by the measurements.")
    citations: list[Citation] = Field(default_factory=list, max_length=6,
                                      description="Passages the rating relies on; at least one unless unmet.")
    reason: str = Field(min_length=20, max_length=2000, description="Why this rating.")


class ReportAssessment(BaseModel):
    """One entry per report criterion."""

    model_config = ConfigDict(extra="forbid")
    items: list[ReportItem] = Field(description="Exactly one entry for each of the eight criteria.")
