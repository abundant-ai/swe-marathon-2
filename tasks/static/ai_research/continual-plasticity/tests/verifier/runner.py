"""Orchestration: load the private inputs, run the registered checks, aggregate."""

from __future__ import annotations

import os

from verifier import config as private_inputs
from verifier import isolation, scoring
from verifier.contracts import (
    CheckResult,
    EvaluationError,
    RegisteredCheck,
    VerificationContext,
    VerificationResult,
)
from verifier.registry import CHECKS, GATES


def aggregate(context: VerificationContext) -> VerificationResult:
    """Turn the completed checks and evidence into the result and the reward.

    Called by :func:`verify` after every check has run or been skipped.

    Args:
        context: Holds the configuration, the completed checks and the
            evidence they collected, including the pass mark.

    Returns:
        The result, whose metrics hold ``reward`` and what it was computed
        from. ``gates`` is the package gate; ``a_sub`` and
        ``all_seeds_completed`` are present only when it passed.

    Raises:
        EvaluationError: The package gate passed but no usable late accuracy
            was measured, which only a fault on the trusted side can cause.
    """
    config, evidence = context.config, context.evidence
    status = {check.requirement: check.status for check in context.completed}
    gates = all(status.get(name) == "passed" for name in GATES)
    a_sub = evidence.late_accuracy if gates else None
    all_completed = status.get("learner_runs") == "passed"
    try:
        outcome = scoring.score(
            gates,
            all_completed,
            a_sub,
            evidence.pass_mark.accuracy,
            config.pass_margin,
        )
    except ValueError as error:
        raise EvaluationError(f"the reward cannot be computed: {error}") from error
    metrics: dict[str, float] = {
        "reward": outcome.reward,
        "gates": float(gates),
        "a_pass": evidence.pass_mark.accuracy,
        "pass_margin": config.pass_margin,
        "reaches_pass_mark": float(outcome.reaches_pass_mark),
    }
    if a_sub is not None:
        metrics["a_sub"] = a_sub
        metrics["all_seeds_completed"] = float(all_completed)
    return VerificationResult(
        passed=outcome.passed, checks=tuple(context.completed), metrics=metrics
    )


def run_check(check: RegisteredCheck, context: VerificationContext) -> CheckResult:
    """Run one registered check and classify an unexpected exception.

    A check that only reads what the submission delivered cannot be allowed
    to turn that delivery into an evaluation error: a file name or a source
    file crafted to make the check raise would withhold the reward, where
    the delivery should simply fail the check.

    Args:
        check: The check to run, with its ``on_error`` policy.
        context: Passed to the check.

    Returns:
        The check's own result; or ``failed`` when it raised and its policy
        is ``failed``; or ``skipped``, with the scan's flags emptied, when
        its policy is ``skipped``.

    Raises:
        EvaluationError: The check raised it, whatever its policy.
        Exception: Anything a check with policy ``raise`` raised.
    """
    try:
        return check.function(context)
    except EvaluationError:
        raise
    except Exception as error:
        # Classified by the check's policy.
        if check.on_error == "raise":
            raise
        detail = f"{type(error).__name__}: {error}"[:500]
        if check.on_error == "skipped":
            context.evidence.flags = ()
            return CheckResult(
                check.name,
                "skipped",
                f"the check could not process the delivery ({detail})",
            )
        return CheckResult(
            check.name,
            "failed",
            f"the delivery could not be processed ({detail})",
        )


def verify(context: VerificationContext) -> VerificationResult:
    """Run registered requirement checks and aggregate their results.

    Loads and validates every private input before any compute is spent,
    closes the protected directories, then runs the registry in order,
    skipping a check whose prerequisite did not pass. An exception from a
    check is classified by :func:`run_check`.

    Args:
        context: Trusted paths and settings. ``config``, ``problem``,
            ``references``, ``evidence`` and ``completed`` are filled in.

    Returns:
        The completed evaluation. A failing submission still returns a
        result, with reward zero when the package gate failed.

    Raises:
        EvaluationError: A private input is missing or invalid, the pass
            system's late accuracy is not strictly between 0 and 100, the
            pass margin is not below it,
            privileges cannot be dropped as configured, the isolation
            self-check failed, or the trusted side of a run failed.
    """
    # Read first on its own so that the report of a later failure shows it.
    context.config = private_inputs.load_config(context.private_dir)
    inputs = private_inputs.load_private_inputs(
        context.private_dir, context.harness_dir
    )
    context.config, context.problem = inputs.config, inputs.problem
    context.references = inputs.references
    context.evidence.pass_mark = inputs.pass_mark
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
            result = run_check(check, context)
        context.completed.append(result)
    return aggregate(context)
