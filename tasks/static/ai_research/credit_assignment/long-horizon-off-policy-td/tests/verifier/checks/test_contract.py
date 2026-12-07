"""Requirement: the learner honors the functional contract.

Covers import and construction in both modes; the published ``update``
benchmark (16 episodes of 1,000 steps, A = 8, k = 64, on one core, under the
time limit); the submitted unit tests, which must exist and pass; completed
runs within the time and memory limits; linearity of ``q_values`` in the
features (recovered weights reproduce reported values on the feature map and
on random feature combinations); and identical values at every checkpoint
when a run is repeated, once with extra ``q_values`` calls interleaved and
once without, which also shows that ``q_values`` leaves the state unchanged.
"""

from __future__ import annotations

import os

import numpy as np

from verifier.contracts import CheckResult, VerificationContext
from verifier.runs import changed_originals, parallel, run_benchmark, run_case, run_unit_tests, source_audit

DETERMINISM_RTOL = 1e-9
COUNTEREXAMPLES = ("baird", "two_state", "kolter", "random_counterexample")


def repeat_problem(first, second) -> str | None:
    """Why two runs of one case with the same updates disagree, or ``None``."""
    if first.failure is not None or second.failure is not None:
        return None
    if first.diverged != second.diverged or len(first.checkpoint_q) != len(second.checkpoint_q):
        return "repeated run diverged differently"
    a, b = first.initial_q, second.initial_q
    if (a is None) != (b is None) or (a is not None and (a.shape != b.shape or not np.allclose(
            a, b, rtol=DETERMINISM_RTOL, atol=DETERMINISM_RTOL))):
        return "repeated run gave different values before the first update"
    for i, (a, b) in enumerate(zip(first.checkpoint_q, second.checkpoint_q, strict=True)):
        if a.shape != b.shape or not np.allclose(a, b, rtol=DETERMINISM_RTOL, atol=DETERMINISM_RTOL):
            return f"repeated run gave different values at checkpoint {i + 1}"
    return None


def test_contract(context: VerificationContext) -> CheckResult:
    """Run the benchmark and unit tests, then each contract case twice and compare."""
    problems = []
    bench = run_benchmark(context)
    if bench["failure"] is not None:
        problems.append(f"benchmark: {bench['failure']}")
    tests = run_unit_tests(context)
    if tests["failure"] is not None:
        problems.append(f"unit tests: {tests['failure']}")
    workspace_lab = context.app / "credit_lab"
    # Local fixture workspaces carry no library copy; a graded workspace always must.
    edited = ([] if context.quick and not os.path.lexists(workspace_lab)
              else changed_originals(workspace_lab, context.library / "credit_lab", ("*.py", "*.md")))
    if edited:
        problems.append("the provided credit_lab in the workspace was changed or removed: " + ", ".join(edited[:10]))
    cases = context.ladder["contract"]
    # The repeat replays the first run's batches and behavior packets, so both runs see identical inputs.
    firsts = parallel(context, [lambda c=c: run_case(context, c, c.seeds[0], probe=True, purity=True,
                                                     keep_checkpoints=True, record_inputs=True)
                                for c in cases])
    seconds = parallel(context, [lambda c=c, f=f: run_case(context, c, c.seeds[0], keep_checkpoints=True,
                                                           replay=f.inputs)
                                 for c, f in zip(cases, firsts, strict=True)])
    runs = [r for pair in zip(firsts, seconds, strict=True) for r in pair]
    details = {"benchmark": bench, "unit_tests": tests, "source_audit": source_audit(context.app),
               "credit_lab_changed": edited, "cases": []}
    for index, case in enumerate(cases):
        first, second = runs[2 * index], runs[2 * index + 1]
        details["cases"].append({"case": case.id, "runs": [first.record(), second.record()]})
        for run in (first, second):
            if run.failure is not None:
                problems.append(f"{case.id}: {run.failure.splitlines()[-1] if run.failure else ''}")
            elif run.diverged and case.family not in COUNTEREXAMPLES:
                problems.append(f"{case.id}: values diverged")
        problem = repeat_problem(first, second)
        if problem is not None:
            problems.append(f"{case.id}: {problem}")
    slowest = max((r.slowest_ms_per_kstep for r in runs), default=0.0)
    metrics = {"cases": float(len(cases)), "slowest_ms_per_kstep": slowest, "problems": float(len(problems)),
               "benchmark_seconds": float(bench["seconds"]),
               "peak_rss_bytes": float(max([bench["peak_rss"], *(r.peak_rss for r in runs)]))}
    if problems:
        return CheckResult("contract", "failed", "; ".join(sorted(set(problems)))[:2000], metrics, details)
    return CheckResult("contract", "passed",
                       f"benchmark {bench['seconds']:.2f}s per batch; unit tests passed; {len(cases)} cases ran "
                       "twice with identical, linear values", metrics, details)
