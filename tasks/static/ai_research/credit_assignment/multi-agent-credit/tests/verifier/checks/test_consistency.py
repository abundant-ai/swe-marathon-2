"""Consistency on small tabular games and stability on strongly off-policy ones."""

from __future__ import annotations

import math
import time

from verifier.contracts import CheckResult, VerificationContext
from verifier.scoring import TRIVIAL_ERROR
from verifier.runs import elapsed, parallel, remote_opener, run_evaluation_case


NAME = "consistency"


def passes(context: VerificationContext, case, run) -> tuple[bool, str]:
    """Whether one consistency or stability run passes, and why not."""
    sc = context.scoring
    if not run.ok:
        return False, run.error[:300]
    final = run.curve[-1]
    if case.group == "consistency":
        ok = (final["value"] <= sc.consistency_value and final["shapley"] <= sc.consistency_credit
              and final["counterfactual"] <= sc.consistency_credit)
        return ok, "" if ok else "final errors above the consistency thresholds"
    ref = context.references[case.id]
    if run.max_value > sc.bound_factor * ref["value_scale"]:
        return False, f"value estimate {run.max_value:.3g} above {sc.bound_factor} × max |V^π|"
    for key in ("shapley", "counterfactual", "value"):
        limit = sc.stability_factor * min(ref["final"][key], TRIVIAL_ERROR) + sc.tau
        if not math.isfinite(final[key]) or final[key] > limit:
            return False, f"final {key} error {final[key]:.3g} above {limit:.3g}"
    return True, ""


def test_consistency(context: VerificationContext) -> CheckResult:
    """Fraction of consistency and stability cases passed (fixed denominator)."""
    start = time.monotonic()
    cases = [c for c in context.cases if c.group in ("consistency", "stability")]
    if not cases:
        return CheckResult(NAME, "skipped", "no cases selected", {"score": 0.0})
    opener = remote_opener(context, context.shared["slots"], context.shared["code"])
    runs = parallel(context, [lambda c=c: run_evaluation_case(context, opener, c) for c in cases])
    details, passed = [], 0
    for case, run in zip(cases, runs, strict=True):
        ok, why = passes(context, case, run)
        passed += ok
        details.append({**run.record(), "group": case.group, "passed": ok, "reason": why})
    score = passed / len(cases)
    return CheckResult("consistency", "passed" if passed == len(cases) else "failed",
                       f"{passed}/{len(cases)} consistency and stability cases passed",
                       {"score": score, "seconds": elapsed(start)}, details)
