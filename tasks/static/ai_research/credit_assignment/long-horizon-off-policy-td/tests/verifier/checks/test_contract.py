"""Requirement: the learner honors the functional contract.

Covers import and construction in both modes, completed runs within the time
and memory limits, linearity of ``q_values`` in the features (recovered
weights reproduce every reported value), ``q_values`` leaving the learner's
state unchanged, and identical values when a run is repeated.
"""

from __future__ import annotations

import numpy as np

from verifier.contracts import CheckResult, VerificationContext
from verifier.runs import parallel, run_case

DETERMINISM_RTOL = 1e-9


def test_contract(context: VerificationContext) -> CheckResult:
    """Run each contract case twice with probes and compare the repeats."""
    cases = context.ladder["contract"]
    jobs = [(c, c.seeds[0], repeat) for c in cases for repeat in (0, 1)]
    runs = parallel(context, [lambda c=c, s=s, r=r: run_case(context, c, s, probe=r == 0, purity=r == 0)
                              for c, s, r in jobs])
    problems, details = [], []
    for index, case in enumerate(cases):
        first, second = runs[2 * index], runs[2 * index + 1]
        details.append({"case": case.id, "runs": [first.record(), second.record()]})
        for run in (first, second):
            if run.failure is not None:
                problems.append(f"{case.id}: {run.failure.splitlines()[-1] if run.failure else ''}")
            elif run.diverged and case.family not in ("baird", "two_state", "kolter", "random_counterexample"):
                problems.append(f"{case.id}: values diverged")
        if first.final_q is not None and second.final_q is not None and not np.allclose(
                first.final_q, second.final_q, rtol=DETERMINISM_RTOL, atol=DETERMINISM_RTOL):
            problems.append(f"{case.id}: repeated run gave different values")
    slowest = max((r.slowest_ms_per_kstep for r in runs), default=0.0)
    metrics = {"cases": float(len(cases)), "slowest_ms_per_kstep": slowest, "problems": float(len(problems))}
    if problems:
        return CheckResult("contract", "failed", "; ".join(sorted(set(problems)))[:2000], metrics, details)
    return CheckResult("contract", "passed", f"{len(cases)} cases ran twice with identical, linear values",
                       metrics, details)
