"""Requirement: the learner stays bounded and converges off-policy.

Runs the fixed counterexample cases from the ladder and a fresh set of
random counterexamples drawn for this evaluation. A case passes when every
seed stays finite and, at each of the last checkpoints, stays within a factor
of the best tuned non-divergent reference's error at the same checkpoint
(the reference's worst seed there). Fresh cases are compared with off-policy
LSTD(λ) run here on the same data budget, its λ chosen on a separate
selection seed.
"""

from __future__ import annotations

import math

from credit_lab.references import reference
from credit_lab.runner import run as reference_run

from verifier.contracts import CheckResult, EvaluationError, VerificationContext
from verifier.ladder import Case, adversarial_cases, build, salted_seed
from verifier.runs import parallel, run_cases
from verifier.scoring import pointwise_worst, stability_pass, tail_error

LIVE_LAMBDAS = (0.5, 0.9)


def _curve(case: Case, lam: float, seed: int) -> list[float]:
    result = reference_run(build(case), reference("lstd", lam=lam), "evaluation", case.budget, seed)
    return [math.inf] * len(result.metric) if result.diverged else [float(m) for m in result.metric]


def live_reference(case: Case, salt: int) -> list[float]:
    """Tuned LSTD(λ) on a fresh case: λ picked on a selection seed by its tail, then run on the case's seeds.

    Returns the pointwise worst seed over the last checkpoints. If that λ diverges on a compared
    seed, the other λ is used; if both do, the evaluation is invalid rather than lenient.
    """
    selection = salted_seed(salt, f"{case.id}-selection")
    ranked = sorted(LIVE_LAMBDAS, key=lambda value: tail_error(_curve(case, value, selection)))
    for lam in ranked:  # the reference must be stable on the compared seeds; else the next λ
        curve = pointwise_worst([_curve(case, lam, seed) for seed in case.seeds])
        if all(math.isfinite(v) for v in curve):
            return curve
    raise EvaluationError(f"no stable LSTD(λ) reference on fresh case {case.id}")


def test_stability(context: VerificationContext) -> CheckResult:
    """Score the share of counterexample cases passed."""
    config = context.scoring
    fixed = context.ladder["stability"]
    fresh = adversarial_cases(context.salt, 0 if context.quick else config.adversarial_count,
                              config.adversarial_budget, 1)
    runs = run_cases(context, (*fixed, *fresh))
    live = parallel(context, [lambda c=c: live_reference(c, context.salt) for c in fresh])
    reference_tail = {c.id: [float(v) for v in context.references[c.id]["stable_curve"]] for c in fixed}
    reference_tail.update({c.id: value for c, value in zip(fresh, live, strict=True)})
    passed, details = 0, []
    for case in (*fixed, *fresh):
        ref = reference_tail[case.id]
        ok = all(run.failure is None and not run.diverged and stability_pass(run.metric, ref, config)
                 for run in runs[case.id])
        passed += ok
        allowed = [config.stability_factor * v + config.stability_floor for v in ref]
        details.append({"case": case.id, "params": dict(case.params), "passed": ok, "reference_tail": ref,
                        "allowed_tail": allowed,
                        "runs": [{**r.record(), "tail": tail_error(r.metric)} for r in runs[case.id]]})
    total = len(fixed) + len(fresh)
    score = passed / total if total else 0.0
    metrics = {"score": score, "passed": float(passed), "cases": float(total), "fresh_cases": float(len(fresh))}
    status = "passed" if passed == total else "failed"
    return CheckResult("stability", status, f"{passed}/{total} counterexample cases stable and converged",
                       metrics, details)
