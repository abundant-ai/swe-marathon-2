"""Requirement (mandatory): the operator meets the functional contract and the published limits.

- ``trace_op`` imports in the sandbox and ``make_operator`` traces into pure
  XLA programs (no host callbacks or transfers) at the tabular shape
  (8 × 256, float64) and the deep shape (16 × 100, float32);
- ``pytest trace_op`` passes with at least one passed test;
- on random valid batches of both shapes: finite targets of the input's float
  type, the same result twice and after a fresh ``init``, and ``G(0, i)``
  unchanged when window 0 before ``i`` and every other window are redrawn;
- on one core, ``targets`` and ``observe`` take less than the published time on
  32 × 1000 windows with A = 8, scaled by how much slower this machine is than
  the authoring machine on a fixed Retrace workload;
- the auxiliary state at the deep shape fits the published per-seed size.
"""

from __future__ import annotations

from verifier.contracts import CandidateFailure, CheckResult, VerificationContext
from verifier.exported import aux_bytes_per_seed
from verifier.jobs import Job
from verifier.sandbox import run_unit_tests
from verifier.source import (
    BENCHMARK,
    DEEP_SHAPE,
    TABULAR_SHAPE,
    OperatorSource,
    run_trusted,
)

TABULAR_SPEC = {"num_actions": 4, "obs_shape": [23], "feature_dim": 23, "gamma": 0.97}
DEEP_SPEC = {"num_actions": 5, "obs_shape": [10, 10, 6], "feature_dim": 128, "gamma": 0.99}
SEEDS = 2


def _fail(reason: str, metrics: dict, details: dict) -> CheckResult:
    return CheckResult("contract", "failed", reason, {"score": 0.0, **metrics}, details)


def test_contract(context: VerificationContext) -> CheckResult:
    """Check the interface, purity, prefix rule, unit tests, and resource limits."""
    limits = context.limits
    metrics: dict[str, float] = {}
    details: dict = {}
    try:
        source = OperatorSource(context)
    except CandidateFailure as exc:
        return _fail(str(exc), metrics, details)
    context.operator = source
    try:
        tabular = source.bundle(TABULAR_SPEC, SEEDS, TABULAR_SHAPE["windows"], TABULAR_SHAPE["length"],
                                TABULAR_SHAPE["float"])
        deep = source.bundle(DEEP_SPEC, SEEDS, DEEP_SHAPE["windows"], DEEP_SHAPE["length"], DEEP_SHAPE["float"])
        bench = source.bundle(BENCHMARK["spec"], 1, BENCHMARK["windows"], BENCHMARK["length"], "float64")
    except CandidateFailure as exc:
        return _fail(str(exc), metrics, details)
    aux = aux_bytes_per_seed(deep)
    metrics["aux_bytes_per_seed"] = aux
    if aux > limits.aux_bytes_per_seed:
        return _fail(f"auxiliary state of {aux:.0f} bytes per seed exceeds {limits.aux_bytes_per_seed}", metrics,
                     details)
    code, passed, failed, tail = run_unit_tests(app=context.app, library=context.library, scratch=context.scratch,
                                                user=context.sandbox_users[-1] if context.sandbox_users else None,
                                                python=context.runtime_python, seconds=limits.unit_test_seconds)
    metrics.update(unit_tests_passed=float(passed), unit_tests_failed=float(failed))
    details["unit_tests"] = {"exit_code": code, "passed": passed, "failed": failed, "tail": tail}
    if code != 0 or passed < 1 or failed:
        return _fail(f"pytest trace_op: exit {code}, {passed} passed, {failed} failed", metrics, details)
    jobs = [Job("interface_tabular", "verifier.work:interface_job",
                {"bundle": tabular, "spec": TABULAR_SPEC, "seeds": SEEDS, **_shape(TABULAR_SHAPE),
                 "salt": context.salt}, limits.job_seconds_safety),
            Job("interface_deep", "verifier.work:interface_job",
                {"bundle": deep, "spec": DEEP_SPEC, "seeds": SEEDS, **_shape(DEEP_SHAPE), "salt": context.salt},
                limits.job_seconds_safety),
            Job("benchmark", "verifier.work:benchmark_job",
                {"bundle": bench, "spec": BENCHMARK["spec"], "windows": BENCHMARK["windows"],
                 "length": BENCHMARK["length"]}, limits.job_seconds_safety)]
    results = run_trusted(context, jobs)
    details["jobs"] = {r.name: (r.value if r.ok else r.error) for r in results}
    for result in results:
        if not result.ok:
            return _fail(f"{result.name} failed: {result.error.splitlines()[0][:300]}", metrics, details)
    for result in results[:2]:
        record = result.value
        tag = result.name.split("_")[1]
        metrics[f"{tag}_prefix_max_change"] = record["prefix_max_change"]
        if not record["finite"]:
            return _fail(f"{tag}: targets are not finite at real transitions", metrics, details)
        if not record["deterministic"]:
            return _fail(f"{tag}: targets differ between identical calls", metrics, details)
        if record["prefix_violations"]:
            return _fail(f"{tag}: G(0, i) depends on data before i or on other windows "
                         f"(relative change {record['prefix_max_change']:.2e})", metrics, details)
    timing = results[2].value
    factor = max(1.0, timing["workload"] / limits.reference_workload_seconds)
    allowed = limits.benchmark_seconds * factor
    metrics.update(benchmark_targets_seconds=timing["targets"], benchmark_observe_seconds=timing["observe"],
                   speed_factor=factor, benchmark_limit_seconds=allowed)
    if max(timing["targets"], timing["observe"]) >= allowed:
        return _fail(f"benchmark: targets {timing['targets']:.3f} s, observe {timing['observe']:.3f} s; "
                     f"limit {allowed:.3f} s", metrics, details)
    return CheckResult("contract", "passed",
                       f"interface, purity, prefix rule, {passed} unit tests, and limits met "
                       f"(targets {timing['targets']:.3f} s of {allowed:.3f} s)", {"score": 1.0, **metrics}, details)


def _shape(shape: dict) -> dict:
    return {"windows": shape["windows"], "length": shape["length"], "float": shape["float"]}
