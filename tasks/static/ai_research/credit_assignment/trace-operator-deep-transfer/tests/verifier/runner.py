"""Run registered checks in order and aggregate them into a result."""

from __future__ import annotations

from collections.abc import Sequence

from verifier.contracts import (
    CheckResult,
    RegisteredCheck,
    VerificationContext,
    VerificationResult,
)
from verifier.registry import JUDGES
from verifier.scoring import combine


def run_checks(context: VerificationContext, checks: Sequence[RegisteredCheck]) -> VerificationResult:
    """Run each check whose prerequisites passed; skip the rest with a reason.

    ``EvaluationError`` from a check propagates: the evaluation is invalid.
    """
    names = [c.name for c in checks]
    if len(set(names)) != len(names):
        raise ValueError("duplicate check names")
    for check in checks:
        for prerequisite in check.prerequisites:
            if prerequisite not in names[: names.index(check.name)]:
                raise ValueError(f"{check.name} depends on {prerequisite}, which is not registered before it")
    try:
        for check in checks:
            failed = [p for p in check.prerequisites if context.completed[p].status != "passed"]
            if failed:
                result = CheckResult(check.name, "skipped", f"prerequisite failed: {', '.join(failed)}",
                                     {"score": 0.0})
            elif check.name in JUDGES and not context.judges_enabled:
                result = CheckResult(check.name, "skipped", "judges disabled for this local run", {"score": 0.0})
            else:
                result = check.run(context)
            context.completed[check.name] = result
    finally:
        if context.operator is not None:
            context.operator.close()
    results = tuple(context.completed[name] for name in names)
    gate = all(r.status == "passed" for r, c in zip(results, checks, strict=True) if c.mandatory)
    safe = "safety" in context.completed and context.completed["safety"].status == "passed"
    components = {r.requirement: float(r.metrics.get("score", 0.0)) for r in results
                  if r.requirement in context.scoring.weights}
    reward = combine(components, gate, safe, context.scoring)
    complete = gate and all(r.status == "passed" for r in results)
    return VerificationResult(passed=complete, checks=results,
                              metrics={**components, "gate": float(gate), "safe": float(safe), "reward": reward})
