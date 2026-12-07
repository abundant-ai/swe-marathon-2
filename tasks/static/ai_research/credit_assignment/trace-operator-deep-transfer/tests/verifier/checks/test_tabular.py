"""Requirement: in the trace-cutting regime, the tabular learner does better than tuned Retrace and RBIS.

Each private case is a tabular instance with long delays and strong
off-policyness, run with the trusted learner for a fixed number of steps on
several seeds. E is the mean over seeds of the area under the error curve
(evaluation: relative error at the decision states; control: shortfall of the
normalized greedy return). E_B is the better of tuned Retrace and tuned RBIS,
measured the same way when the cases were made. Credit per case is
``scoring.tabular_case``; the score is the mean over cases.
"""

from __future__ import annotations

import math

import numpy as np

from verifier.contracts import CandidateFailure, CheckResult, VerificationContext
from verifier.jobs import Job
from verifier.scoring import tabular_case
from verifier.source import TABULAR_SHAPE, run_trusted, spec_of_tabular


def test_tabular(context: VerificationContext) -> CheckResult:
    """Run every tabular case and compare with the stored reference."""
    cases = context.cases["tabular"]
    jobs, failures = [], {}
    for case in cases:
        try:
            bundle = context.operator.bundle(spec_of_tabular(case["instance"]), len(case["seeds"]),
                                             TABULAR_SHAPE["windows"], TABULAR_SHAPE["length"],
                                             TABULAR_SHAPE["float"])
        except CandidateFailure as exc:
            failures[case["name"]] = str(exc)
            continue
        jobs.append(Job(case["name"], "verifier.work:tabular_job",
                        {"bundle": bundle, "instance": case["instance"], "seeds": case["seeds"],
                         "steps": case["steps"]}, context.limits.job_seconds_tabular))
    per_case = {}
    for result in run_trusted(context, jobs):
        if not result.ok:
            failures[result.name] = result.error
            continue
        per_case[result.name] = result.value
    credits, records = [], {}
    for case in cases:
        name = case["name"]
        reference = float(context.references["tabular"][name]["area"])
        value = per_case.get(name)
        area = float(np.mean(value["area"])) if value is not None else math.inf
        credit = tabular_case(area, reference, context.scoring)
        credits.append(credit)
        records[name] = {"area": area, "reference_area": reference,
                         "reference": context.references["tabular"][name].get("best"), "credit": credit,
                         "seeds": value["area"] if value else None, "error": failures.get(name, "")[:2000]}
    score = float(np.mean(credits)) if credits else 0.0
    beaten = sum(1 for r in records.values() if r["area"] < r["reference_area"])
    metrics = {"score": score, "cases": float(len(cases)), "cases_better_than_reference": float(beaten)}
    summary = "; ".join(f"{k}: E {v['area']:.3g} vs {v['reference_area']:.3g}" for k, v in records.items())
    status = "failed" if failures else "passed"
    prefix = f"{len(failures)} cases failed to run; " if failures else ""
    return CheckResult("tabular", status, f"{prefix}{beaten}/{len(cases)} cases better than the reference; "
                       + summary[:1500], metrics, records)
