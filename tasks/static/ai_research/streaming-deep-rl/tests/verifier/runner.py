"""Gather evidence, run the registered checks and compute the reward."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor

from verifier import execution, sandbox, scoring
from verifier.contracts import (
    CheckResult,
    RunOutcome,
    RunPlan,
    VerificationContext,
    VerificationResult,
)
from verifier.evidence import Evidence
from verifier.registry import REGISTRY


def _build(
    context: VerificationContext, learner: str, plan: RunPlan, root
) -> tuple[dict[str, bytes] | None, str]:
    """Export ``learner`` from ``root`` for the shapes one run presents."""
    shape, action = execution.presented_shapes(plan)
    return sandbox.build_programs(
        root,
        context.trusted_root,
        learner,
        shape,
        action,
        plan.task.steps,
        context.config.export_timeout_sec,
    )


def _regime(presentation) -> str | None:
    """Name the hard condition of a run's presentation."""
    from runner.presentation import regime_of

    return regime_of(presentation)


def gather(context: VerificationContext) -> Evidence:
    """Build the submission for every run and execute every run.

    Args:
        context: Paths, private settings and this evaluation's salt.

    Returns:
        The evidence every check reads. Runs whose learner could not be built
        are recorded as failed runs, so the set of runs never shrinks.

    Raises:
        EvaluationError: Trusted code failed.
    """
    config = context.config
    plans = tuple(execution.plan_runs(config, context.salt))
    built: dict[int, dict[str, bytes]] = {}
    failures: dict[int, str] = {}
    from runner.package import package_problems

    if package_problems(context.app_root / "streamer"):
        failures = {index: "package files were rejected" for index in range(len(plans))}
    else:
        with ThreadPoolExecutor(config.jobs) as pool:
            results = list(
                pool.map(
                    lambda plan: _build(context, "streamer", plan, context.app_root),
                    plans,
                )
            )
        for index, (programs, reason) in enumerate(results):
            if programs is None:
                failures[index] = f"{plans[index].task.name}: {reason}"
            else:
                built[index] = programs

    jobs = [
        (
            plans[index],
            built[index],
            config.copy_cosine,
            config.copy_share,
            config.checkpoints,
        )
        for index in sorted(built)
    ]
    executed = dict(
        zip(
            sorted(built),
            execution.execute_all(jobs, config.jobs, config.run_timeout_sec),
        )
    )
    outcomes = tuple(
        executed.get(index)
        or RunOutcome(plan, None, failures.get(index, "not built"), (), {}, (), 0.0)
        for index, plan in enumerate(plans)
    )
    return Evidence(context, plans, failures, outcomes)


def verify(context: VerificationContext) -> VerificationResult:
    """Run registered requirement checks and aggregate their results.

    Args:
        context: Paths, private settings and this evaluation's salt.

    Returns:
        Every check's result, whether all mandatory checks passed, and the
        metrics including ``reward``.
    """
    evidence = gather(context)
    results: dict[str, CheckResult] = {}
    for entry in REGISTRY:
        blocked = [
            name for name in entry.prerequisites if results[name].status != "passed"
        ]
        if blocked:
            results[entry.requirement] = CheckResult(
                entry.requirement, "skipped", f"depends on {', '.join(blocked)}"
            )
        else:
            results[entry.requirement] = entry.check(evidence)
    mandatory = all(
        results[entry.requirement].status == "passed"
        for entry in REGISTRY
        if entry.mandatory
    )
    metrics = scoring.performance(evidence.outcomes)
    metrics["reward"] = scoring.reward(
        metrics["performance"],
        mandatory,
        results["research_record"].status == "passed",
        context.config.report_discount,
    )
    metrics["runs_failed"] = float(
        sum(1 for outcome in evidence.outcomes if outcome.failure)
    )
    metrics["score_raw"] = metrics["performance"]
    raw = {
        "score_raw": metrics["score_raw"],
        "definition": (
            "Mean over the task families present of the per-task fraction of the floor-to-ceiling gap closed "
            "(each clipped to [-1, 1]), floored at 0. A completed run counts with its measured score and a failed run "
            "as one whole gap below the floor, which is also the lowest value a completed run can count as. Computed before the mandatory-check gate and the "
            "research-record discount, so any threshold or reward formula can be applied afterwards."
        ),
        "score_standard_error": scoring.standard_error(evidence.outcomes),
        "reward": metrics["reward"],
        "mandatory_checks_passed": mandatory,
        "research_record_complete": results["research_record"].status == "passed",
        "report_discount": context.config.report_discount,
        "checks": {name: result.status for name, result in results.items()},
        "families": {
            key.split("/", 1)[1]: value
            for key, value in metrics.items()
            if key.startswith("family/")
        },
        "tasks": scoring.task_details(evidence.outcomes),
        "runs": [
            {
                "task": o.plan.task.name,
                "scored": o.plan.task.scored,
                "steps": o.steps,
                "seed": o.plan.seed,
                "extra": o.plan.presentation.extra,
                "observation_scale": o.plan.presentation.observation_scale,
                "reward_scale": o.plan.presentation.reward_scale,
                "regime": _regime(o.plan.presentation),
                "reward_delay": o.plan.presentation.delay,
                "blank_probability": o.plan.presentation.blank,
                "change_step": o.plan.presentation.change_step,
                "score": o.score,
                "score_used": scoring.run_score(o) if o.plan.task.scored else None,
                "failure": o.failure,
                "rule_flags": dict(o.rule_flags),
                "closest_parameter_follower": o.closest_pair,
                "closest_parameter_follower_share": o.closest_share,
                "seconds": o.seconds,
            }
            for o in evidence.outcomes
        ],
        "salt": context.salt,
    }
    (context.output / "score_raw.json").write_text(json.dumps(raw, indent=2))
    return VerificationResult(mandatory, tuple(results.values()), metrics)
