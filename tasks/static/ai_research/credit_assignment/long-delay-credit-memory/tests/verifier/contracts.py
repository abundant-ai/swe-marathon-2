"""Shared result types and the error that withholds a reward."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


class EvaluationError(RuntimeError):
    """The verifier itself failed (environment fault, judge outage): write no reward, rerun."""


@dataclass
class RunOutcome:
    """One training run of the submitted agent and the evaluation of its policy.

    Attributes:
        instance: Ladder id of the instance.
        seed: Training seed.
        status: ``ok``, ``timeout``, ``memory``, ``crash``, or ``invalid`` (malformed policy output).
        normalized_return: Normalized return over the evaluation episodes; 0 unless ``ok``... see ``solved``.
        detail: Error text or notes.
        metrics: Train seconds, peak RSS, episodes used, value gap, decision accuracy, step times, and so on.
    """

    instance: str
    seed: int
    status: str
    normalized_return: float = float("nan")
    detail: str = ""
    metrics: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.status == "ok"

    def to_dict(self) -> dict[str, Any]:
        return {"instance": self.instance, "seed": self.seed, "status": self.status,
                "normalized_return": self.normalized_return, "detail": self.detail[:2000], "metrics": self.metrics}


@dataclass
class CheckResult:
    """One gate row or scored component."""

    name: str
    status: str  # "passed", "failed", or "skipped"
    detail: str
    metrics: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "status": self.status, "detail": self.detail, "metrics": self.metrics}
