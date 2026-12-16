"""Gather evidence, run the registered checks and compute the reward."""

from __future__ import annotations

import json
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path

from verifier import execution, package_scan, sandbox, scoring
from verifier.contracts import (
    CheckResult,
    Description,
    GameOutcome,
    Preset,
    VerificationContext,
    VerificationResult,
)
from verifier.evidence import Evidence
from verifier.registry import REGISTRY


def gather(context: VerificationContext) -> Evidence:
    """Scan the submission, build it for every game and run every game.

    Args:
        context: Paths, private settings and this evaluation's salt.

    Returns:
        The evidence every check reads. A game whose programs could not be built
        or loaded is recorded as a failed game, so the set of games never shrinks.

    Raises:
        EvaluationError: Trusted code or the machine failed.
    """
    config = context.config
    plans = execution.plan_games(config, context.salt)
    method = context.app_root / "method"
    isolation = sandbox.isolation(config.allow_unprivileged)
    package = tuple(package_scan.package_problems(method, config.max_method_bytes))
    preset = (
        Preset(("the method directory was rejected",))
        if package
        else package_scan.read_preset(method, config.total_steps, config.env_kwargs)
    )
    failures: dict[str, str] = {}
    descriptions: dict[str, Description] = {}
    results: dict[str, dict] = {}
    runner = sandbox.identity(sandbox.RUN_USER, config.allow_unprivileged)
    programs_root = Path(tempfile.mkdtemp(prefix="programs-"))
    programs_root.chmod(0o755)
    scratch: list[Path] = [programs_root]
    try:
        if package or preset.problems:
            failures = {plan.name: "the method was not built" for plan in plans}
        else:
            sandbox.protect(method)
            with ThreadPoolExecutor(config.jobs) as pool:
                built = list(
                    pool.map(
                        lambda plan: sandbox.build_programs(
                            preset.document,
                            plan.env_id,
                            len(plan.seeds),
                            config.total_steps,
                            config.max_program_bytes,
                            config.export_timeout_sec,
                            config.export_memory_bytes,
                            config.allow_unprivileged,
                        ),
                        plans,
                    )
                )
            jobs = []
            for plan, (files, reason) in zip(plans, built):
                if files is None:
                    failures[plan.name] = reason
                    continue
                jobs.append(
                    {
                        "name": plan.name,
                        "directory": str(
                            execution.store_programs(programs_root, plan.name, files)
                        ),
                        "env_id": plan.env_id,
                        "seeds": len(plan.seeds),
                        "env_kwargs": dict(config.env_kwargs),
                        "x64": preset.x64,
                        "max_bytes": config.max_program_bytes,
                    }
                )
            described = execution.run_all(
                execution.describe,
                jobs,
                config.jobs,
                config.describe_timeout_sec,
                runner,
            )
            ready = []
            for job, result in zip(jobs, described):
                if "timeout" in result:
                    failures[job["name"]] = (
                        f"loading the programs took longer than {result['timeout']} seconds"
                    )
                elif "failure" in result:
                    failures[job["name"]] = result["failure"]
                else:
                    descriptions[job["name"]] = execution.description_of(result)
                    ready.append(job)
            by_name = {plan.name: plan for plan in plans}
            runs = []
            for job in ready:
                plan = by_name[job["name"]]
                out = execution.scratch_for(runner, f"run-{plan.name}-")
                scratch.append(out)
                runs.append(
                    {
                        **job,
                        "seeds": list(plan.seeds),
                        "out": str(out),
                        "probe_seed": plan.probe_seed,
                        "watch_seed": plan.watch_seed,
                        "total_steps": config.total_steps,
                        "final_fraction": config.final_fraction,
                        "block_steps": config.block_steps,
                        "log_interval": config.log_interval,
                        "probe_every": config.probe_every,
                        "history": config.history,
                        "checkpoints": config.checkpoints,
                        "watched_lanes": config.watched_lanes,
                        "copy_cosine": config.copy_cosine,
                        "copy_share": config.copy_share,
                        "device": config.device,
                        "cpu_fallback": config.cpu_fallback,
                    }
                )
            # One game at a time on the GPU: each process takes the device's memory.
            workers = 1 if config.device == "gpu" else config.jobs
            trained = execution.run_all(
                execution.train, runs, workers, config.run_timeout_sec, runner
            )
            results = {job["name"]: result for job, result in zip(runs, trained)}
    finally:
        for path in scratch:
            execution.remove(path)
    outcomes = []
    for plan in plans:
        if plan.name in failures:
            outcomes.append(
                GameOutcome(plan, failure=f"not built: {failures[plan.name]}")
            )
        elif "timeout" in results[plan.name]:
            seconds = results[plan.name]["timeout"]
            outcomes.append(
                GameOutcome(
                    plan, failure=f"the run exceeded its budget of {seconds} seconds"
                )
            )
        else:
            outcomes.append(execution.outcome_of(plan, results[plan.name]))
    return Evidence(
        context,
        plans,
        package,
        preset,
        failures,
        descriptions,
        tuple(outcomes),
        isolation,
    )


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
    record = results["research_record"].status == "passed"
    discount = context.config.report_discount
    raw = scoring.raw_score(evidence.outcomes)
    metrics = {
        "score_raw": raw,
        "reward": scoring.reward(raw, mandatory, record, discount),
        "games_failed": float(
            sum(1 for o in evidence.outcomes if not scoring.usable(o))
        ),
    }
    for outcome in evidence.outcomes:
        metrics[f"game/{outcome.plan.name}"] = scoring.normalised(outcome)
    evidence_file = {
        "score_raw": raw,
        "definition": (
            "Mean over the games of clip((final - low) / (high - low), 0, 1), where final is the mean over "
            "seeds of the mean return of the episodes ending in the last tenth of the run, low is the classic "
            "Q(lambda) example and high the replay DQN. A game that did not build or finish counts as 0. "
            "Computed before the mandatory-check gate and the research-record discount."
        ),
        "reward": metrics["reward"],
        "mandatory_checks_passed": mandatory,
        "research_record_complete": record,
        "report_discount": discount,
        "checks": {name: result.status for name, result in results.items()},
        "games": scoring.game_details(evidence.outcomes),
        "programs": {
            name: asdict(d) | {"scalars": len(d.scalars)}
            for name, d in evidence.descriptions.items()
        },
        "preset": {
            "per_game_settings": list(evidence.preset.per_game),
            "replaced_by_the_verifier": list(evidence.preset.ignored),
            "x64": evidence.preset.x64,
        },
        "settings": {
            "total_steps": context.config.total_steps,
            "seeds_per_game": context.config.seeds,
            "block_steps": context.config.block_steps,
            "history": context.config.history,
            "probe_every": context.config.probe_every,
            "device": context.config.device,
        },
        "isolation": dict(evidence.isolation),
        "salt": context.salt,
    }
    (context.output / "score_raw.json").write_text(json.dumps(evidence_file, indent=2))
    return VerificationResult(mandatory, tuple(results.values()), metrics)
