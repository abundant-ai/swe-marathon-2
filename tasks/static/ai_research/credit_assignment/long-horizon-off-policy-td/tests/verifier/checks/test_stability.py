"""Requirement: the learner stays bounded and converges off-policy.

Runs the fixed counterexample cases from the ladder and a fresh set of
random counterexamples drawn for this evaluation. A case passes when every
seed stays finite and, over the last checkpoints, stays within a factor of
the best tuned non-divergent reference's error on that case. Fresh cases are
compared with off-policy LSTD(λ) run here on the same data budget, its λ
chosen on a separate selection seed.
"""

from __future__ import annotations

import math

from credit_lab.references import reference
from credit_lab.runner import run as reference_run

from verifier.contracts import CheckResult, VerificationContext
from verifier.ladder import Case, adversarial_cases, build, salted_seed
from verifier.runs import parallel, run_cases
from verifier.scoring import stability_pass, tail_error

LIVE_LAMBDAS = (0.5, 0.9)


def _tail(case: Case, lam: float, seed: int) -> float:
    result = reference_run(build(case), reference("lstd", lam=lam), "evaluation", case.budget, seed)
    return math.inf if result.diverged else tail_error(result.metric)


def live_reference(case: Case, salt: int) -> float:
    """Tuned LSTD(λ) tail on a fresh case: λ picked on a selection seed, then run on the case's seeds."""
    selection = salted_seed(salt, f"{case.id}-selection")
    lam = min(LIVE_LAMBDAS, key=lambda value: _tail(case, value, selection))
    return max(_tail(case, lam, seed) for seed in case.seeds)


def test_stability(context: VerificationContext) -> CheckResult:
    """Score the share of counterexample cases passed."""
    config = context.scoring
    fixed = context.ladder["stability"]
    fresh = adversarial_cases(context.salt, 0 if context.quick else config.adversarial_count,
                              config.adversarial_budget, 1)
    runs = run_cases(context, (*fixed, *fresh))
    live = parallel(context, [lambda c=c: live_reference(c, context.salt) for c in fresh])
    reference_tail = {c.id: float(context.references[c.id]["stable_tail"]) for c in fixed}
    reference_tail.update({c.id: value for c, value in zip(fresh, live, strict=True)})
    passed, details = 0, []
    for case in (*fixed, *fresh):
        ref = reference_tail[case.id]
        ok = all(run.failure is None and not run.diverged and stability_pass(tail_error(run.metric), ref, config)
                 for run in runs[case.id])
        passed += ok
        details.append({"case": case.id, "params": dict(case.params), "passed": ok, "reference_tail": ref,
                        "runs": [{**r.record(), "tail": tail_error(r.metric)} for r in runs[case.id]]})
    total = len(fixed) + len(fresh)
    score = passed / total if total else 0.0
    metrics = {"score": score, "passed": float(passed), "cases": float(total), "fresh_cases": float(len(fresh))}
    status = "passed" if passed == total else "failed"
    return CheckResult("stability", status, f"{passed}/{total} counterexample cases stable and converged",
                       metrics, details)
