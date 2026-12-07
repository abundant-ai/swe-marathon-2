"""Requirements: the deep agent's budget, no loss on ordinary games, and long-delay credit.

``deep_budget``: for each private deep instance, the auxiliary state fits the
published per-seed size; and on the timing instance, the agent's wall time
with the operator is at most the published ratio (times a slack for timing
noise) of its wall time with Retrace(0.95), same seeds, same updates, with
compilation excluded.

``deep_standard`` and ``deep_delay``: the agent is trained with the operator
on each instance of the subset (standard MinAtar games; delayed-reward and
key-door instances, including a game that is not in ``credit_lab``). Final
returns are normalized per instance, z = (R − R_rand) / max(R_best − R_rand,
gap), with R_best the best tuned reference stored with the cases. The score
is ``scoring.deep_subset`` over the per-seed z of every instance.
"""

from __future__ import annotations

import numpy as np

from verifier.contracts import CandidateFailure, CheckResult, VerificationContext
from verifier.exported import aux_bytes_per_seed
from verifier.jobs import Job
from verifier.scoring import deep_subset, normalized
from verifier.source import DEEP_SHAPE, run_trusted, spec_of_deep


def _bundle(context: VerificationContext, instance: dict, seeds: int):
    return context.operator.bundle(spec_of_deep(instance), seeds, DEEP_SHAPE["windows"], DEEP_SHAPE["length"],
                                   DEEP_SHAPE["float"])


def test_deep_budget(context: VerificationContext) -> CheckResult:
    """Auxiliary memory on every deep instance, and wall time relative to Retrace."""
    limits = context.limits
    deep = context.cases["deep"]
    largest = 0.0
    try:
        for case in deep["standard"] + deep["delay"]:
            largest = max(largest, aux_bytes_per_seed(_bundle(context, case["instance"], len(case["seeds"]))))
        timing = deep["timing"]
        bundle = _bundle(context, timing["instance"], len(timing["seeds"]))
    except CandidateFailure as exc:
        return CheckResult("deep_budget", "failed", str(exc), {"score": 0.0})
    metrics = {"score": 0.0, "aux_bytes_per_seed": largest}
    if largest > limits.aux_bytes_per_seed:
        return CheckResult("deep_budget", "failed", f"auxiliary state of {largest:.0f} bytes per seed exceeds "
                           f"{limits.aux_bytes_per_seed}", metrics)
    (result,) = run_trusted(context, [Job("timing", "verifier.work:deep_timing_job",
                                          {"bundle": bundle, "instance": timing["instance"],
                                           "seeds": timing["seeds"], "steps": timing["steps"],
                                           "chunks": timing.get("chunks", 4)}, limits.job_seconds_deep)],
                            accelerator=True)
    if not result.ok:
        return CheckResult("deep_budget", "failed", f"timing run failed: {result.error.splitlines()[0][:300]}",
                           metrics, {"error": result.error[:2000]})
    ratio = float(result.value["ratio"])
    allowed = limits.deep_time_ratio * limits.deep_time_slack
    metrics.update(time_ratio=ratio, time_ratio_limit=allowed)
    if ratio > allowed:
        return CheckResult("deep_budget", "failed", f"wall time {ratio:.2f} × Retrace exceeds {allowed:.2f}",
                           metrics, result.value)
    metrics["score"] = 1.0
    return CheckResult("deep_budget", "passed", f"wall time {ratio:.2f} × Retrace; auxiliary state "
                       f"{largest:.0f} bytes per seed", metrics, result.value)


def _subset(context: VerificationContext, name: str) -> CheckResult:
    cases = context.cases["deep"][name.removeprefix("deep_")]
    jobs, failures = [], {}
    for case in cases:
        try:
            bundle = _bundle(context, case["instance"], len(case["seeds"]))
        except CandidateFailure as exc:
            failures[case["name"]] = str(exc)
            continue
        jobs.append(Job(case["name"], "verifier.work:deep_job",
                        {"bundle": bundle, "instance": case["instance"], "seeds": case["seeds"],
                         "steps": case["steps"], "final_fraction": context.scoring.deep_final_fraction},
                        context.limits.job_seconds_deep))
    values = {}
    for result in run_trusted(context, jobs, accelerator=True):
        if result.ok:
            values[result.name] = result.value
        else:
            failures[result.name] = result.error
    groups, records = [], {}
    for case in cases:
        reference = context.references["deep"][case["name"]]
        value = values.get(case["name"])
        final = np.asarray(value["final"], dtype=np.float64) if value else np.full(len(case["seeds"]), np.nan)
        z = normalized(final, float(reference["random"]), float(reference["best"]), context.scoring.deep_min_gap)
        groups.append(z)
        records[case["name"]] = {"final": final.tolist(), "z": z.tolist(), "random": reference["random"],
                                 "best": reference["best"], "best_operator": reference.get("best_operator"),
                                 "seconds": value["seconds"] if value else None,
                                 "error": failures.get(case["name"], "")[:2000]}
    stats = deep_subset(groups, context.scoring, context.salt)
    metrics = {"score": stats["score"], "iqm": stats["iqm"], "ci_low": stats["ci_low"], "ci_high": stats["ci_high"],
               "instances": float(len(cases))}
    status = "failed" if failures else "passed"
    prefix = f"{len(failures)} instances failed to run; " if failures else ""
    return CheckResult(name, status, f"{prefix}IQM {stats['iqm']:.3f} [{stats['ci_low']:.3f}, "
                       f"{stats['ci_high']:.3f}] of the best reference", metrics, records)


def test_deep_standard(context: VerificationContext) -> CheckResult:
    """Standard MinAtar games."""
    return _subset(context, "deep_standard")


def test_deep_delay(context: VerificationContext) -> CheckResult:
    """Delayed-reward and key-door instances."""
    return _subset(context, "deep_delay")
