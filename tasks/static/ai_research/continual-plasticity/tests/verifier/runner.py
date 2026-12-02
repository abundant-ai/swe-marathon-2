"""Orchestration: load the private inputs, run the registered checks, aggregate."""

from __future__ import annotations

import os

from verifier import config as private_inputs
from verifier import isolation, scoring
from verifier.contracts import (
    CheckResult,
    EvaluationError,
    VerificationContext,
    VerificationResult,
)
from verifier.registry import CHECKS, GATES


def aggregate(context: VerificationContext) -> VerificationResult:
    """Turn the completed checks and evidence into the result and the reward.

    Called by :func:`verify` after every check has run or been skipped.

    Args:
        context: Holds the configuration, the completed checks and the
            evidence they collected.

    Returns:
        The result, whose metrics hold ``reward`` and its components.
    """
    config, evidence = context.config, context.evidence
    status = {check.requirement: check.status for check in context.completed}
    gates = all(status.get(name) == "passed" for name in GATES)
    late = evidence.late_mean if gates else None
    credit = (
        scoring.performance(late, config.l_best, config.margin, config.range)
        if late is not None
        else 0.0
    )
    records = scoring.records_fraction(evidence.records)
    metrics: dict[str, float] = {
        "reward": scoring.reward(gates, credit, records),
        "gates": float(gates),
        "performance": credit,
        "records": records,
        "l_best": config.l_best,
        "margin": config.margin,
        "range": config.range,
    }
    if late is not None:
        metrics["late_mean"] = late
    if gates and evidence.early_mean is not None:
        metrics["early_mean"] = evidence.early_mean
    return VerificationResult(
        passed=scoring.passed(gates, late, config.l_best, config.margin),
        checks=tuple(context.completed),
        metrics=metrics,
    )


def verify(context: VerificationContext) -> VerificationResult:
    """Run registered requirement checks and aggregate their results.

    Loads and validates every private input before any compute is spent,
    closes the protected directories, then runs the registry in order,
    skipping a check whose prerequisite did not pass.

    Args:
        context: Trusted paths and settings. ``config``, ``problem``,
            ``references``, ``evidence`` and ``completed`` are filled in.

    Returns:
        The completed evaluation. A failing submission still returns a
        result, with reward zero when a gate failed.

    Raises:
        EvaluationError: A private input is missing or invalid, privileges
            cannot be dropped as configured, the isolation self-check
            failed, or the trusted side of a run failed.
    """
    context.config = private_inputs.load_config(context.private_dir)
    context.problem = private_inputs.load_problem(context.harness_dir, context.config)
    context.references = private_inputs.load_references(
        context.private_dir, context.config, context.problem
    )
    private_inputs.require_private_data(context.private_dir)
    for device in context.config.devices:
        isolation.device_binding(device)
    if context.isolation.drop_privileges:
        if os.geteuid() != 0:
            raise EvaluationError("dropping privileges requires root")
        if len(context.config.devices) > context.isolation.accounts:
            raise EvaluationError(
                f"config.json lists {len(context.config.devices)} devices but only "
                f"{context.isolation.accounts} learner accounts exist"
            )
        isolation.seal_directories(context.isolation.sealed_dirs)
        isolation.close_shared_directories(context.isolation.shared_dirs)

    context.completed.clear()
    for check in CHECKS:
        status = {done.requirement: done.status for done in context.completed}
        unmet = [name for name in check.requires if status.get(name) != "passed"]
        if unmet:
            result = CheckResult(
                check.name, "skipped", f"requires {', '.join(unmet)} to pass"
            )
        else:
            result = check.function(context)
        context.completed.append(result)
    return aggregate(context)
