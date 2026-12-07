"""Contract gate: unit tests, interface, prefix dependence, decentralization, purity, determinism, speed."""

from __future__ import annotations

from verifier.contracts import CandidateFailure, CheckResult, VerificationContext
from verifier.gate import benchmark, smoke, smoke_instances, unit_tests
from verifier.sandbox import Slots, stage_code


def test_contract(context: VerificationContext) -> CheckResult:
    """Pass only if every contract requirement holds; the reward is zero otherwise."""
    details: dict = {}
    try:
        code = stage_code(context)
        context.shared["code"] = code
        slots = Slots(context.sandbox_users, context.limits.workers)
        context.shared["slots"] = slots
        details.update(unit_tests(context, code))
        details["smoke"] = [smoke(context, slots, code, inst) for inst in smoke_instances()]
        details.update(benchmark(context, slots, code))
    except CandidateFailure as exc:
        return CheckResult("contract", "failed", str(exc)[:1500], {"score": 0.0}, details)
    metrics = {"score": 1.0, **{k: v for k, v in details.items() if isinstance(v, float)}}
    return CheckResult("contract", "passed", "every contract requirement holds", metrics, details)
