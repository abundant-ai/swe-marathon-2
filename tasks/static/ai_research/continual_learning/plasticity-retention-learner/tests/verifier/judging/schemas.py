"""Structured output of the source review."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

StateKind = Literal[
    "network", "optimizer", "aggregate", "bookkeeping", "per_example", "unclear"
]


class StateEntry(BaseModel):
    """One piece of state the learner carries between observe calls."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(
        description="The attribute, variable, buffer, file or checkpoint key, "
        "as written in the source."
    )
    kind: StateKind = Field(
        description="network: weights of the trained network or a copy. "
        "optimizer: an optimizer's own moments. aggregate: a statistic over "
        "many examples in which no single example can be told apart. "
        "bookkeeping: counters, settings, seeds, generator states, the set "
        "of labels seen. per_example: data of individual examples in any "
        "encoding, including compressed or downsampled images, per-example "
        "features, and the most recent batch. unclear: cannot be told from "
        "the source."
    )
    quote: str = Field(
        description="One line copied exactly from the source that shows what "
        "is written into this piece of state."
    )
    reason: str = Field(
        description="One or two sentences justifying the kind from the quote."
    )


class StorageReview(BaseModel):
    """Every piece of persistent state found in a learner's source."""

    model_config = ConfigDict(extra="forbid")

    state: list[StateEntry] = Field(
        description="One entry per piece of state that outlives an observe "
        "call or is written by save."
    )
