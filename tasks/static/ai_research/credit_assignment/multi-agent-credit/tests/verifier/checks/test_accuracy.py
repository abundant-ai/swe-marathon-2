"""Shapley and counterfactual credit accuracy against the best tuned reference, per case."""

from __future__ import annotations

import time

from verifier.contracts import CheckResult, VerificationContext
from verifier.runs import elapsed, parallel, remote_opener, run_evaluation_case
from verifier.scoring import curve_area, improvement_term


NAME = "shapley"


def test_accuracy(context: VerificationContext) -> CheckResult:
    """Mean per-case terms for Shapley credit (score) and counterfactual credit (``counterfactual``)."""
    start = time.monotonic()
    sc = context.scoring
    cases = [c for c in context.cases if c.group == "accuracy"]
    if not cases:
        return CheckResult(NAME, "skipped", "no cases selected", {"score": 0.0})
    opener = remote_opener(context, context.shared["slots"], context.shared["code"])
    runs = parallel(context, [lambda c=c: run_evaluation_case(context, opener, c) for c in cases])
    context.shared["accuracy_runs"] = dict(zip([c.id for c in cases], runs, strict=True))
    terms = {"shapley": [], "counterfactual": []}
    details = []
    for case, run in zip(cases, runs, strict=True):
        ref = context.references[case.id]
        record = {**run.record()}
        for key in terms:
            area = curve_area([p[key] for p in run.curve], sc.error_cap) if run.ok else float("inf")
            term = improvement_term(area, ref["area"][key], sc) if run.ok else 0.0
            terms[key].append(term)
            record[f"{key}_area"], record[f"{key}_reference"], record[f"{key}_term"] = area, ref["area"][key], term
        details.append(record)
    shapley = sum(terms["shapley"]) / len(cases)
    counterfactual = sum(terms["counterfactual"]) / len(cases)
    context.shared["counterfactual_score"] = counterfactual
    return CheckResult("shapley", "passed", f"Shapley {shapley:.3f}, counterfactual {counterfactual:.3f} over "
                       f"{len(cases)} cases", {"score": shapley, "counterfactual": counterfactual,
                                               "seconds": elapsed(start)}, details)


def test_counterfactual(context: VerificationContext) -> CheckResult:
    """The counterfactual component, measured by ``test_accuracy``."""
    score = context.shared.get("counterfactual_score", 0.0)
    return CheckResult("counterfactual", "passed", f"counterfactual {score:.3f}", {"score": score})


def test_fidelity(context: VerificationContext) -> CheckResult:
    """Mean per-case term for the credit-induced policy gradient, on accuracy cases with N ≤ 4."""
    sc = context.scoring
    runs = context.shared.get("accuracy_runs", {})
    cases = [c for c in context.cases if c.group == "accuracy" and c.fidelity]
    terms, details = [], []
    for case in cases:
        run = runs.get(case.id)
        ref = context.references[case.id]["fidelity"]
        value = run.fidelity if run is not None and run.ok and run.fidelity is not None else float("inf")
        term = improvement_term(min(value, sc.error_cap), ref, sc) if run is not None and run.ok else 0.0
        terms.append(term)
        details.append({"case": case.id, "error": value, "reference": ref, "term": term})
    score = sum(terms) / len(cases) if cases else 0.0
    return CheckResult("fidelity", "passed", f"gradient fidelity {score:.3f} over {len(cases)} cases",
                       {"score": score}, details)
