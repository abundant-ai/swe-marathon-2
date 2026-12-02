"""Write the detailed report, and the reward only for a completed evaluation."""

from __future__ import annotations

import json
import os
from dataclasses import asdict
from pathlib import Path
from typing import Any

from verifier.contracts import VerificationContext, VerificationResult
from verifier.registry import GATES, REPORT_ONLY

REWARD_FILES = ("reward.json", "reward.txt")
REPORT_FILE = "report.json"


def remove_rewards(output: Path) -> None:
    """Delete any reward file in the output directory.

    Called at the start of every evaluation and again on an evaluation
    error, so a stale or partial reward can never be read.

    Args:
        output: The output directory; it may not exist yet.
    """
    for name in (*REWARD_FILES, ".reward.pending"):
        (output / name).unlink(missing_ok=True)


def _seed_records(context: VerificationContext) -> list[dict[str, Any]]:
    """Lay out every seed's measurements beside its reference run.

    Args:
        context: Holds outcomes, references and per-seed differences.

    Returns:
        One record per seed with its status, timing, log tail and, per
        increment, the submission's accuracy, the reference's, and ``D``.
    """
    records: list[dict[str, Any]] = []
    for outcome in context.evidence.outcomes:
        reference = context.references.get(outcome.seed)
        differences = context.evidence.differences.get(outcome.seed)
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
                "session_seconds": sum(item.seconds for item in outcome.increments),
                "increments": increments,
                "differences_points": list(differences) if differences else None,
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
        A JSON-serialisable mapping with the status, the reward and its
        components, every gate with its reason, the per-seed and
        per-increment accuracies and differences, timing, the package
        measurements, the isolation facts and the static-scan flags.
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
        for name in GATES
        if name in by_name
    }
    report["checks"] = [
        {**asdict(check), "report_only": check.requirement in REPORT_ONLY}
        for check in checks
    ]
    report["summary"] = {
        "late_mean": evidence.late_mean,
        "early_mean": evidence.early_mean,
        "l_best": config.l_best if config is not None else None,
        "margin": config.margin if config is not None else None,
        "range": config.range if config is not None else None,
        "records": dict(evidence.records),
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
    report["static_scan_flags"] = [asdict(flag) for flag in evidence.flags]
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
