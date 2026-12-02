"""Write the detailed report, and the reward only for a completed evaluation."""

from __future__ import annotations

import json
import math
import os
import shutil
from dataclasses import asdict
from pathlib import Path
from typing import Any

from verifier.contracts import VerificationContext, VerificationResult
from verifier.registry import REPORT_ONLY, REPORTED_CONDITIONS

REWARD_FILES = ("reward.json", "reward.txt")
REPORT_FILE = "report.json"


def remove_rewards(output: Path) -> None:
    """Delete any reward file in the output directory.

    Called at the start of every evaluation and again on an evaluation
    error, so a stale or partial reward can never be read.

    Args:
        output: The output directory; it may not exist yet.

    Raises:
        OSError: An entry at a reward path cannot be removed.
    """
    for name in (*REWARD_FILES, ".reward.pending"):
        path = output / name
        try:
            path.unlink(missing_ok=True)
        except (IsADirectoryError, PermissionError):
            # A directory planted at the reward's path; unlink reports it as
            # either error depending on the system.
            if path.is_symlink() or not path.is_dir():
                raise
            shutil.rmtree(path)


def _seed_records(context: VerificationContext) -> list[dict[str, Any]]:
    """Lay out every seed's measurements beside its reference run.

    Accuracies per increment stay fractions in [0, 1], as the harness
    records them; late means and differences are in percent and points.

    Args:
        context: Holds outcomes, the pass system's runs and late means.

    Returns:
        One record per seed with its status, its timing on each clock
        (``increment_seconds`` is the sum the time limit applies to), the
        clock that ended the run when one did, the log tail, its late
        mean beside the pass system's and, per increment, the submission's
        accuracy, the pass system's, and the difference in points.
    """
    pass_mark = context.evidence.pass_mark
    records: list[dict[str, Any]] = []
    for outcome in context.evidence.outcomes:
        reference = context.references.get(outcome.seed)
        increments = []
        for item in outcome.increments:
            row = asdict(item)
            if reference is not None and item.index < len(reference.test_accuracy):
                row["reference_test_accuracy"] = reference.test_accuracy[item.index]
                row["difference_points"] = 100.0 * (
                    item.test_accuracy - reference.test_accuracy[item.index]
                )
            increments.append(row)
        records.append(
            {
                "seed": outcome.seed,
                "device": outcome.device,
                "status": outcome.status,
                "reason": outcome.reason,
                "class_order": list(outcome.class_order),
                "wall_seconds": outcome.wall_seconds,
                "increment_seconds": math.fsum(
                    item.seconds for item in outcome.increments
                ),
                "session_wall_seconds": outcome.session_wall_seconds,
                "time_clock": outcome.time_clock,
                "session_deadline_fired": outcome.session_deadline_fired,
                "increments": increments,
                "late_mean": context.evidence.seed_late_means.get(outcome.seed),
                "pass_late_mean": (
                    pass_mark.by_seed.get(outcome.seed)
                    if pass_mark is not None
                    else None
                ),
                "log_tail": outcome.log_tail,
            }
        )
    return records


def build_report(
    context: VerificationContext | None,
    result: VerificationResult | None,
    error: str | None,
) -> dict[str, Any]:
    """Assemble the JSON report of one evaluation.

    Args:
        context: The evaluation's context, possibly partly filled; ``None``
            when it could not be built.
        result: The completed evaluation, or ``None`` on an evaluation error.
        error: Diagnostic text of an evaluation error.

    Returns:
        A JSON-serialisable mapping with the status, the reward, ``passed``,
        a summary holding ``a_sub``, ``a_pass``, ``pass_margin`` and the
        per-seed late means (zero for a seed the learner failed), the
        package gate and the seed runs with their reasons (``gates``),
        the per-seed and per-increment accuracies, timing, the package
        measurements, the isolation facts and the static-scan flags in two
        lists: ``needs_review`` and ``permitted`` (listed for context).
    """
    report: dict[str, Any] = {
        "status": "completed" if result is not None else "evaluation_error",
        "error": error,
        "reward": result.metrics["reward"] if result is not None else None,
        "passed": result.passed if result is not None else None,
        "metrics": dict(result.metrics) if result is not None else {},
    }
    if context is None:
        return report
    evidence, config = context.evidence, context.config
    checks = context.completed
    by_name = {check.requirement: check for check in checks}
    report["config"] = asdict(config) if config is not None else None
    report["problem"] = asdict(context.problem) if context.problem is not None else None
    report["gates"] = {
        name: {
            "passed": by_name[name].status == "passed",
            "status": by_name[name].status,
            "reason": by_name[name].explanation,
        }
        for name in REPORTED_CONDITIONS
        if name in by_name
    }
    report["checks"] = [
        {**asdict(check), "report_only": check.requirement in REPORT_ONLY}
        for check in checks
    ]
    pass_mark = evidence.pass_mark
    gates_hold = result is not None and result.metrics.get("gates") == 1.0
    report["summary"] = {
        "reward": result.metrics["reward"] if result is not None else None,
        "passed": result.passed if result is not None else None,
        "a_sub": evidence.late_accuracy if gates_hold else None,
        "a_pass": pass_mark.accuracy if pass_mark is not None else None,
        "pass_margin": config.pass_margin if config is not None else None,
        "pass_system": config.pass_system if config is not None else None,
        "late_start": config.late_start if config is not None else None,
        "seed_late_means": {
            str(seed): mean for seed, mean in evidence.seed_late_means.items()
        },
        "pass_seed_late_means": (
            {str(seed): mean for seed, mean in pass_mark.by_seed.items()}
            if pass_mark is not None
            else {}
        ),
    }
    snapshot = evidence.package
    report["package"] = {
        "present": snapshot.present if snapshot is not None else None,
        "entries": [asdict(entry) for entry in snapshot.entries[:500]]
        if snapshot is not None
        else [],
        "ignored": list(snapshot.ignored) if snapshot is not None else [],
        "compressed_bytes": evidence.compressed_bytes,
        "violations": list(evidence.package_violations or ()),
    }
    report["static_scan_flags"] = {
        section: [asdict(flag) for flag in evidence.flags if flag.section == section]
        for section in ("needs_review", "permitted")
    }
    report["isolation"] = dict(evidence.isolation)
    report["seeds"] = _seed_records(context)
    return report


def write_outputs(
    output: Path,
    context: VerificationContext | None,
    result: VerificationResult | None,
    error: str | None,
) -> None:
    """Write ``report.json`` and, for a completed evaluation, ``reward.json``.

    The reward is written last and atomically, so a failure while writing
    the report leaves no reward behind.

    Args:
        output: The output directory; created when missing.
        context: The evaluation's context, when one was built.
        result: The completed evaluation; ``None`` means no reward.
        error: Diagnostic text of an evaluation error.

    Raises:
        OSError: A file cannot be written. No reward file exists afterwards
            unless it was written completely.
    """
    output.mkdir(parents=True, exist_ok=True)
    remove_rewards(output)
    report = build_report(context, result, error)
    (output / REPORT_FILE).write_text(
        json.dumps(report, indent=2, sort_keys=True, default=str) + "\n",
        encoding="utf-8",
    )
    if result is None:
        return
    pending = output / ".reward.pending"
    pending.write_text(
        json.dumps({"reward": float(result.metrics["reward"])}) + "\n",
        encoding="utf-8",
    )
    os.replace(pending, output / REWARD_FILES[0])
