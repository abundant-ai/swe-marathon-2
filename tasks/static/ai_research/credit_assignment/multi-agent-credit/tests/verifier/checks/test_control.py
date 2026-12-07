"""Decentralized control: exact team return against the best tuned reference and the optimum."""

from __future__ import annotations

import math
import time

from verifier.contracts import CheckResult, VerificationContext
from verifier.runs import elapsed, parallel, remote_opener, run_control_case
from verifier.scoring import control_term


NAME = "control"


def test_control(context: VerificationContext) -> CheckResult:
    """Mean per-case control term at the final checkpoint."""
    start = time.monotonic()
    cases = [c for c in context.cases if c.group == "control"]
    if not cases:
        return CheckResult(NAME, "skipped", "no cases selected", {"score": 0.0})
    opener = remote_opener(context, context.shared["slots"], context.shared["code"])
    runs = parallel(context, [lambda c=c: run_control_case(context, opener, c) for c in cases])
    terms, details = [], []
    for case, run in zip(cases, runs, strict=True):
        ref = context.references[case.id]
        value = run.curve[-1]["return"] if run.ok else -math.inf
        term = control_term(value, ref["return"], ref["optimal"], ref["uniform"], context.scoring) if run.ok else 0.0
        terms.append(term)
        details.append({**run.record(), "reference_return": ref["return"], "optimal": ref["optimal"],
                        "uniform": ref["uniform"], "term": term})
    score = sum(terms) / len(cases)
    return CheckResult("control", "passed", f"control {score:.3f} over {len(cases)} cases",
                       {"score": score, "seconds": elapsed(start)}, details)
