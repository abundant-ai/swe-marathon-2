"""Structured output of the source review."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

StateKind = Literal[
    "network",
    "fixed_weights",
    "optimizer",
    "weight_estimate",
    "data_statistic",
    "class_module",
    "bookkeeping",
    "per_example",
    "unclear",
]


class StateEntry(BaseModel):
    """One piece of state the learner carries between observe calls."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(
        description="The attribute, variable, buffer, file or checkpoint key, "
        "as written in the source."
    )
    kind: StateKind = Field(
        description="network: weights changed only by gradient steps on a "
        "loss throughout the stream, or a copy or running average of them. "
        "fixed_weights: weights predict computes its scores with that are "
        "left at their initial values, frozen part-way, or whose learning "
        "rate a schedule brings below a tenth of its start. optimizer: an "
        "optimizer's own moments. weight_estimate: one or a few numbers per "
        "weight or per unit, not split by class, such as an importance "
        "estimate, a utility, or a normalisation layer's running mean and "
        "variance. data_statistic: a per-class sum, mean or other moment of "
        "inputs, features or outputs, or a covariance-like matrix, "
        "accumulated over examples, or values set from them, however they "
        "are updated. class_module: weights reserved for one class or "
        "one task beyond an output row and an embedding vector, such as a "
        "per-class or per-task sub-network, expert, mask or density model. "
        "bookkeeping: counters, settings, seeds, generator states, the "
        "labels seen and their counts. per_example: data of individual "
        "examples in any encoding, including compressed or downsampled "
        "images, per-example features, and the most recent batch. unclear: "
        "cannot be told from the source."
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
