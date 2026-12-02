"""Run every evaluation seed inside the learner process; all must complete to pass."""

from __future__ import annotations

import math
import os
import shutil
import tempfile
from pathlib import Path

from verifier import isolation
from verifier.contracts import CheckResult, EvaluationError, VerificationContext
from verifier.evaluation import DeviceSlot, plan_slots, run_seeds
from verifier.package_limits import stage_package


def _probe_slots(
    context: VerificationContext, slots: tuple[DeviceSlot, ...], run_root: Path
) -> list[str]:
    """Confirm, per learner user, that the protected paths are out of reach.

    Args:
        context: Supplies the interpreter and the protected directories.
        slots: Device slots whose users are probed.
        run_root: Directory for the probes' scratch directories.

    Returns:
        The protected paths that were probed.

    Raises:
        EvaluationError: A learner user can read or write a protected path.
    """
    protected = [
        *context.isolation.sealed_dirs,
        context.private_dir / "config.json",
        context.private_dir / "data" / "cifar-100-python" / "test",
        context.private_dir / "data" / "cifar-100-python" / "train",
        context.private_dir / "reference",
        context.app_dir / "learner",
        context.output_dir / "reward.json",
    ]
    for slot in slots:
        if slot.uid is None:
            continue
        scratch = run_root / f"probe{slot.index}"
        scratch.mkdir(mode=0o700)
        os.chown(scratch, slot.uid, slot.uid)
        try:
            isolation.probe_access(
                slot.command_prefix,
                {
                    **isolation.learner_environment(
                        scratch, slot.visible_devices, os.environ, context.python
                    ),
                    **context.extra_environment,
                },
                scratch,
                context.python,
                slot.uid,
                protected,
            )
        finally:
            isolation.clean_after_learner(slot.uid, scratch, context.python)
    return [str(path) for path in protected]


def test_learner_runs(context: VerificationContext) -> CheckResult:
    """Run every evaluation seed and require that all of them complete.

    Runs only after ``package_limits`` passed. Root copies the measured
    source to a read-only directory, checks the isolation, and starts one
    trusted seed process per device. Submitted code is imported only inside
    the learner process. A seed the learner fails does not stop the others:
    every seed gets its run, and the failed ones count as zero later.

    Args:
        context: Supplies configuration, paths and isolation settings; its
            evidence receives ``outcomes`` and ``isolation``.

    Returns:
        ``passed`` when every seed completed all increments with usable
        weights and the seconds recorded for its increments sum to no more
        than the time limit; ``failed`` otherwise, naming every failed seed
        and the first failure's reason. The measurements name the clock
        that ended a run.

    Raises:
        EvaluationError: The isolation does not hold, a directory cannot be
            prepared, or a trusted seed process failed.
    """
    config, problem, snapshot = (
        context.config,
        context.problem,
        context.evidence.package,
    )
    settings = context.isolation
    namespaces: tuple[str, ...] = ()
    process_limit: int | None = None
    if settings.drop_privileges:
        namespaces = isolation.available_namespaces(config.namespaces)
        process_limit = isolation.available_process_limit()
    slots = plan_slots(
        config.devices,
        settings.drop_privileges,
        settings.base_uid,
        namespaces,
        process_limit,
    )
    try:
        context.work_dir.mkdir(mode=0o711, parents=True, exist_ok=True)
        run_root = Path(tempfile.mkdtemp(prefix="run-", dir=context.work_dir))
        os.chmod(run_root, 0o755)
        results_dir = Path(tempfile.mkdtemp(prefix=".seeds-", dir=context.output_dir))
    except OSError as error:
        raise EvaluationError(f"cannot prepare run directories: {error}") from error
    try:
        source_dir = run_root / "src"
        source_dir.mkdir(mode=0o755)
        stage_package(snapshot.sources, source_dir / "learner")
        probed = _probe_slots(context, slots, run_root)
        context.evidence.isolation = {
            "drop_privileges": settings.drop_privileges,
            "uids": [slot.uid for slot in slots],
            "namespaces": list(namespaces),
            "process_limit": process_limit,
            "probed_paths": probed if settings.drop_privileges else [],
            "preflight": context.preflight,
        }
        outcomes = run_seeds(
            context, config, problem, slots, source_dir, run_root, results_dir
        )
    except OSError as error:
        raise EvaluationError(f"cannot prepare the learner's files: {error}") from error
    finally:
        shutil.rmtree(run_root, ignore_errors=True)
        shutil.rmtree(results_dir, ignore_errors=True)
    context.evidence.outcomes = outcomes
    measurements = {
        "seeds": len(outcomes),
        "completed": sum(1 for o in outcomes if o.status == "completed"),
        "failed_seeds": [str(o.seed) for o in outcomes if o.status != "completed"],
        "time_limit_seconds": config.time_limit_seconds,
        "session_deadline_seconds": config.session_deadline_seconds,
        "increment_seconds": {
            str(o.seed): math.fsum(i.seconds for i in o.increments) for o in outcomes
        },
        "session_wall_seconds": {str(o.seed): o.session_wall_seconds for o in outcomes},
        "time_clock": {str(o.seed): o.time_clock for o in outcomes if o.time_clock},
    }
    failed = [o for o in outcomes if o.status == "learner_failed"]
    if failed:
        first = failed[0]
        return CheckResult(
            "learner_runs",
            "failed",
            f"{len(failed)} of {len(outcomes)} seeds did not complete "
            f"(seeds {', '.join(str(o.seed) for o in failed)}); "
            f"seed {first.seed}"
            + (f" (clock: {first.time_clock})" if first.time_clock else "")
            + f": {first.reason[-1500:]}",
            measurements,
        )
    if measurements["completed"] != len(outcomes):
        raise EvaluationError("seeds were left unfinished without a learner failure")
    return CheckResult(
        "learner_runs", "passed", "every seed completed all increments", measurements
    )
