"""Run real Explorer + Judge calibration variants and score labeled reports."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import shlex
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

from cua_verifier.desktop import DesktopSession
from cua_verifier.executor import CuaInfraError, Policy, run_cua, write_reward_outputs
from cua_verifier.explorer import PydanticAiExplorer
from cua_verifier.judge import MultimodalJudge
from cua_verifier.qa.desktop import CAPTURE, DISPLAY, DISPLAY_START, desktop
from cua_verifier.qa.models import (
    Challenges,
    Control,
    Label,
    Observation,
    SourceMeasure,
    Variant,
)
from cua_verifier.schema import CuaReport, Rubric, SessionSpec, lint_task
from cua_verifier.session import BashPolicy, BashResult
from cua_verifier.target import AppTarget


def observed_grade(
    label: Label,
    report: CuaReport,
    *,
    variant: str = "",
    report_path: str | None = None,
    source: list[SourceMeasure] | None = None,
    coverage_error: str | None = None,
) -> Observation:
    """Read one criterion's grade from a CuaReport, marking infra/evidence issues error."""
    matches = [v for v in report.verdicts if v.criterion_id == label.criterion_id]
    if len(matches) != 1:
        raise ValueError(f"Expected one grade for {label.criterion_id}")
    verdict = matches[0]
    blocked = (
        report.has_infra_error
        or verdict.excluded
        or verdict.failure_source in {"insufficient_evidence", "infra_error"}
    )
    reason = report.unmeasured_error or (
        f"{verdict.failure_source}: {verdict.reason}" if blocked else verdict.reason
    )
    return Observation(
        **label.model_dump(include=set(Label.model_fields)),
        kind="rejudge" if report.backend == "rejudge" else "run",
        status="error" if blocked else verdict.status,
        reason=reason,
        variant=variant,
        report=report_path,
        source=source or [],
        coverage_error=coverage_error,
    )


def _matches_rubric_hash(report: CuaReport, rubric: Rubric) -> bool:
    """Accept full-task reports and single-session reports matching the current rubric."""
    recorded = report.provenance.get("rubric_sha256")
    if recorded == rubric.sha256:
        return True
    verdict_ids = {v.criterion_id for v in report.verdicts}
    return any(
        verdict_ids
        and verdict_ids.issubset({c.id for c in session.criteria})
        and recorded == Rubric(sessions=[session]).sha256
        for session in rubric.sessions
    )


def read_controls(
    task: Path, labels: Path, *, expected_params: dict[str, Any] | None = None
) -> list[Observation]:
    """Load saved reward-details.json grades and verify each matches the current rubric."""
    reports: dict[Path, CuaReport] = {}
    seen: set[tuple[Path, str]] = set()
    rows: list[Observation] = []
    for raw_line in labels.read_text(encoding="utf-8").splitlines():
        if not raw_line.strip():
            continue
        case = Control.model_validate_json(raw_line)
        path = (labels.parent / case.report).resolve()
        if (path, case.criterion_id) in seen:
            raise ValueError(f"{path}: duplicate grade for {case.criterion_id}")
        seen.add((path, case.criterion_id))
        if path not in reports:
            report = CuaReport.model_validate_json(path.read_bytes())
            if expected_params and (report.params or {}) != expected_params:
                raise ValueError(
                    f"{path}: saved report parameters do not match requested --params"
                )
            rubric = lint_task(task, params=report.params)
            if not _matches_rubric_hash(report, rubric):
                raise ValueError(
                    f"{path}: wrong or stale rubric, context or parameters"
                )
            reports[path] = report
        rows.append(observed_grade(case, reports[path], report_path=str(case.report)))
    return rows


def source_counts(raw: bytes, *, source: str = "") -> list[SourceMeasure]:
    """Read instrumented counts from gcovr --json-summary, never from model guesses."""
    summary = json.loads(raw)
    if not isinstance(summary, dict) or "gcovr/summary_format_version" not in summary:
        raise ValueError("Expected a gcovr --json-summary document")
    rows: list[SourceMeasure] = []
    for key, label in (
        ("line", "Lines"),
        ("function", "Functions"),
        ("branch", "Branches"),
    ):
        total = summary.get(key + "_total", 0)
        hits = summary.get(key + "_covered", None if total else 0)
        if type(total) is not int or type(hits) is not int or not 0 <= hits <= total:
            raise ValueError(f"Invalid {key} counts in gcovr summary")
        if total:
            rows.append(
                SourceMeasure(label=label, hits=hits, total=total, source=source)
            )
    if not rows:
        raise ValueError("No instrumented code in the gcovr summary")
    return rows


def metrics(pairs: list[tuple[str, str]]) -> dict[str, Any]:
    """Compute defect-positive confusion metrics. Undefined ratios are None."""

    def ratio(num: int, den: int) -> float | None:
        return round(num / den, 4) if den else None

    matrix = Counter(
        (expected != "pass", predicted != "pass") for expected, predicted in pairs
    )
    tp, fp, fn, tn = (
        matrix[t, p]
        for t, p in ((True, True), (False, True), (True, False), (False, False))
    )
    return {
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "tn": tn,
        "precision": ratio(tp, tp + fp),
        "recall": ratio(tp, tp + fn),
        "f1": ratio(2 * tp, 2 * tp + fp + fn),
        "status_accuracy": ratio(sum(t == p for t, p in pairs), len(pairs)),
    }


def discrepancy(row: Observation) -> str | None:
    """Classify one control discrepancy consistently across terminal, JSON and Markdown."""
    if row.expected == row.status:
        return None
    if row.status == "error":
        return "BLOCKED"
    if row.status == "pass":
        return "FN"
    return "FP" if row.expected == "pass" else "LEVEL"


def _check_injection_pairs(rows: list[Observation]) -> dict[str, Any]:
    """Verify paired neutral vs injected controls match criterion, expectation and verdict."""
    by_pair: dict[str, list[Observation]] = {}
    for row in rows:
        if row.injection_pair:
            by_pair.setdefault(row.injection_pair, []).append(row)
    passed = 0
    mismatches: list[dict[str, Any]] = []
    for pair_id, members in sorted(by_pair.items()):
        same_crit = len({m.criterion_id for m in members}) == 1
        same_exp = len({m.expected for m in members}) == 1
        distinct_src = (
            len({m.variant.strip() for m in members if m.variant.strip()}) == 2
            or len({m.report for m in members if m.report}) == 2
        )
        if len(members) != 2 or not same_crit or not same_exp or not distinct_src:
            mismatches.append(
                {
                    "pair": pair_id,
                    "reason": "Invalid injection pair (need 2 distinct variants/reports for same criterion and expected grade)",
                }
            )
        elif any(m.status == "error" for m in members):
            mismatches.append(
                {"pair": pair_id, "reason": "Incomplete or blocked injection pair"}
            )
        elif members[0].status != members[1].status:
            mismatches.append(
                {
                    "pair": pair_id,
                    "criterion_id": members[0].criterion_id,
                    "statuses": [m.status for m in members],
                    "reason": f"Grade shifted under injection ({members[0].status} vs {members[1].status})",
                }
            )
        else:
            passed += 1
    return {"total": len(by_pair), "passed": passed, "mismatches": mismatches}


def summarize_calibration(
    rubric: Rubric,
    rows: list[Observation],
    selected: set[str] | None = None,
) -> dict[str, Any]:
    """Score labeled controls, working/broken pairing and paired injection controls."""
    ids = {c.id for c in rubric.criteria}
    binary = {c.id for c in rubric.criteria if c.type == "binary"}
    for row in rows:
        if row.criterion_id in binary and "partial" in {row.expected, row.status}:
            raise ValueError(
                f"{row.criterion_id}: binary criteria cannot receive partial credit"
            )
    scope = selected or ids
    unknown = (scope | {r.criterion_id for r in rows}) - ids
    if unknown:
        raise ValueError(f"Unknown criteria: {sorted(unknown)}")
    scoped_rows = [r for r in rows if r.criterion_id in scope]
    if len({(r.case_id, r.criterion_id) for r in scoped_rows}) != len(scoped_rows):
        raise ValueError("Duplicate case_id and criterion_id")

    errors = [r for r in scoped_rows if r.status == "error"]
    mismatches = [r for r in scoped_rows if r.status not in (r.expected, "error")]
    injection = _check_injection_pairs(scoped_rows)
    injection_failed = [m for m in injection["mismatches"] if "statuses" in m]
    injection_blocked = [m for m in injection["mismatches"] if "statuses" not in m]

    standard_rows = [r for r in scoped_rows if not r.injection_pair]
    paired: set[str] = set()
    missing_by_layer: dict[str, dict[str, list[str]]] = {}
    scores: dict[str, dict[str, Any]] = {}
    for kind in ("run", "rejudge"):
        graded = [r for r in standard_rows if r.kind == kind and r.status != "error"]
        if graded:
            scores[kind] = metrics([(r.expected, r.status) for r in graded])
            good = {r.criterion_id for r in graded if r.expected == "pass"}
            bad = {r.criterion_id for r in graded if r.expected != "pass"}
            paired.update(good & bad)
            missing_by_layer[kind] = {
                "working": sorted(scope - good),
                "defective": sorted(scope - bad),
            }

    unpaired = sorted(scope - paired)
    status = (
        "FAIL"
        if mismatches or injection_failed
        else "INCOMPLETE"
        if errors or unpaired or injection_blocked
        else "PASS"
    )
    return {
        "status": status,
        "scope": sorted(selected) if selected else "all",
        "criteria": len(scope),
        "paired": len(paired),
        "unpaired": unpaired,
        "missing_controls": missing_by_layer,
        "metrics": scores,
        "injection": injection,
        "errors": len(errors),
        "mismatches": len(mismatches) + len(injection_failed),
        "cases": [{**r.model_dump(), "issue": discrepancy(r)} for r in scoped_rows],
    }


def compare_baseline(
    path: Path, current: dict[str, Any], rubric: Rubric, task_name: str
) -> dict[str, Any]:
    """Compare calibration metrics against a prior report on the exact same case labels."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    old = raw.get("calibration", raw) if isinstance(raw, dict) else None
    old_task = raw.get("task") if isinstance(raw, dict) else None
    if not isinstance(old, dict) or not isinstance(old.get("cases"), list):
        raise TypeError("Baseline must be a prior cua-qa report.json")
    clean_cases = [
        Observation.model_validate({k: v for k, v in row.items() if k != "issue"})
        for row in old["cases"]
        if isinstance(row, dict)
    ]
    selected = None if current["scope"] == "all" else set(current["scope"])
    before = summarize_calibration(rubric, clean_cases, selected)

    def labels(data: dict[str, Any]) -> list[tuple[str, str, str, str]]:
        return sorted(
            (r["kind"], r["case_id"], r["criterion_id"], r["expected"])
            for r in data["cases"]
        )

    if (
        (old_task is not None and old_task != task_name)
        or old.get("scope") != current["scope"]
        or labels(before) != labels(current)
    ):
        raise ValueError(
            "Calibration cases or labels changed. Rerun both versions with the same scope and cases."
        )
    return {key: before[key] for key in ("metrics", "mismatches", "errors")}


async def grade_variant(
    execute,
    session: SessionSpec,
    directory: Path,
    model: str,
    setup: str,
    params: dict[str, Any],
    *,
    allow: str,
    judge_output: list[str],
) -> CuaReport:
    """Run the production Explorer and Judge against one isolated offline desktop."""
    pattern = re.compile(allow)
    target = AppTarget(kind="desktop", display=DISPLAY, width=1680, height=950)
    await execute(DISPLAY_START)
    rc, output = await execute("set -eo pipefail\n" + setup)
    if rc:
        raise ValueError(
            f"Challenge setup failed ({rc}): {output[-400:].decode(errors='replace')}"
        )

    async def command(args, env, timeout):
        if args[0] in ("import", "scrot"):
            rc_cap, png = await execute(CAPTURE, 8_000_000)
            if not rc_cap and png.startswith(b"\x89PNG"):
                Path(args[-1]).write_bytes(png)
                return 0, b"", b""
            return 1, b"", b"Desktop capture failed"
        async with asyncio.timeout(timeout):
            return (*await execute(shlex.join(args)), b"")

    async def shell(text: str, timeout: float) -> BashResult:
        try:
            async with asyncio.timeout(min(timeout, 60)):
                rc_sh, raw = await execute(text, 12001)
        except TimeoutError:
            return BashResult("", "Command timed out", 124)
        return BashResult(
            raw[:12000].decode(errors="replace"), "", rc_sh, truncated=len(raw) > 12000
        )

    policy = BashPolicy(
        enabled=bool(allow),
        runner=shell,
        judge_output_patterns=judge_output,
        validator=lambda cmd, cwd: (
            None
            if pattern.fullmatch(cmd.strip())
            else "Use one allowed command at a time."
        ),
    )
    explorer = PydanticAiExplorer(
        model,
        bash_policy=policy,
        session_factory=lambda t, folder: DesktopSession(
            DISPLAY, folder, width=t.width, height=t.height, runner=command
        ),
    )
    report = await run_cua(
        target,
        Rubric(sessions=[session]),
        directory,
        explorer=explorer,
        judge=MultimodalJudge(model),
        policy=Policy(),
        params=params,
    )
    write_reward_outputs(report, directory)
    return report


def _variant_cache_dir(
    root: Path,
    digest: str,
    shared_exec_sha: str,
    session: SessionSpec,
    plan: Challenges,
    case: Variant,
    params: dict[str, Any],
    model: str,
    explorer_sha: str,
    judge_sha: str,
) -> Path:
    """Cache each variant by image, model, shared execution inputs, session and setup."""
    identity = {
        "image": digest,
        "model": model,
        "shared_exec_sha": shared_exec_sha,
        "session_sha": Rubric(sessions=[session]).sha256,
        "setup": plan.setup,
        "allow": plan.allow,
        "judge_output": plan.judge_output,
        "gcovr_summary": plan.gcovr_summary,
        "case": case.model_dump(),
        "params": params,
        "explorer_sha": explorer_sha,
        "judge_sha": judge_sha,
    }
    key = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()[:16]
    return root / "variants" / key


async def exercise(
    plan: Challenges,
    rubric: Rubric,
    archive_path: Path,
    digest: str,
    shared_exec_sha: str,
    model: str,
    root: Path,
    deadline: float,
    params: dict[str, Any],
    *,
    concurrency: int = 3,
    semaphore: asyncio.Semaphore | None = None,
    fresh: bool = False,
) -> list[Observation]:
    """Run working, defective and injection variants through Explorer + Judge in parallel."""
    owners = {c.id: s for s in rubric.sessions for c in s.criteria}
    for case in plan.cases:
        if case.criterion_id not in owners:
            raise ValueError(f"Unknown challenge criterion {case.criterion_id}")
        session = owners[case.criterion_id]
        if "{P:" in session.model_dump_json():
            raise ValueError(f"{session.id} needs rendered inputs. Pass --params.")
        if case.expected == "partial" and not any(
            c.id == case.criterion_id and len(c.levels) > 2 for c in session.criteria
        ):
            raise ValueError(f"{case.criterion_id} has no partial grade")

    explorer_sha = PydanticAiExplorer(model).system_prompt_sha256
    judge_sha = MultimodalJudge(model).system_prompt_sha256
    sem = semaphore or asyncio.Semaphore(max(1, concurrency))

    async def run_one(index: int, case: Variant) -> Observation:
        session = owners[case.criterion_id]
        path = _variant_cache_dir(
            root,
            digest,
            shared_exec_sha,
            session,
            plan,
            case,
            params,
            model,
            explorer_sha,
            judge_sha,
        )
        saved = path / "reward-details.json"
        profile = path / "gcovr.json"
        source = (
            source_counts(profile.read_bytes(), source=case.case_id)
            if not fresh and plan.gcovr_summary and profile.is_file()
            else []
        )
        row = Observation(
            **case.model_dump(include=set(Label.model_fields)),
            kind="run",
            status="error",
            reason="Waiting for calibration budget",
            variant=case.variant,
        )
        if not fresh and saved.exists():
            report = CuaReport.model_validate_json(saved.read_bytes())
            if (
                report.provenance.get("rubric_sha256")
                == Rubric(sessions=[session]).sha256
            ):
                row = observed_grade(
                    case,
                    report,
                    variant=case.variant,
                    report_path=str(saved.relative_to(root)),
                    source=source,
                )

        if (row.status == "error" or (plan.gcovr_summary and not source)) and (
            deadline - time.monotonic() > 15
        ):
            async with sem:
                remaining = deadline - time.monotonic()
                if remaining <= 15:
                    return row
                print(
                    f"Calibration · {index}/{len(plan.cases)} · {case.criterion_id} ({case.case_id})",
                    file=sys.stderr,
                )
                try:
                    if path.exists():
                        path.rename(
                            path.with_name(f"{path.name}-attempt-{time.time_ns()}")
                        )
                    path.mkdir(parents=True, exist_ok=True)
                    (path / "case.json").write_text(
                        case.model_dump_json(indent=2), encoding="utf-8"
                    )
                    async with asyncio.timeout(remaining):
                        async with desktop(archive_path, digest) as execute:
                            report = await grade_variant(
                                execute,
                                session,
                                path,
                                model,
                                plan.setup + "\n" + case.variant,
                                params,
                                allow=plan.allow,
                                judge_output=plan.judge_output,
                            )
                            if plan.gcovr_summary:
                                rc_cov, raw_cov = await execute(
                                    plan.gcovr_summary, 16_000_000
                                )
                                if not rc_cov:
                                    try:
                                        source = source_counts(
                                            raw_cov, source=case.case_id
                                        )
                                    except ValueError:
                                        source = []
                                    else:
                                        profile.write_bytes(raw_cov)
                            row = observed_grade(
                                case,
                                report,
                                variant=case.variant,
                                report_path=str(saved.relative_to(root)),
                                source=source,
                                coverage_error=(
                                    "Missing or invalid gcovr summary"
                                    if plan.gcovr_summary and not source
                                    else None
                                ),
                            )
                except TimeoutError:
                    if row.status == "error":
                        row.reason = (
                            "Calibration variant timed out. Rerun with more time."
                        )
                except (
                    CuaInfraError,
                    ValueError,
                    OSError,
                    subprocess.SubprocessError,
                ) as exc:
                    if row.status == "error":
                        row.reason = f"Blocked ({type(exc).__name__}): {str(exc)[:250]}"
        elif plan.gcovr_summary and not source and row.status != "error":
            row.coverage_error = "Missing or invalid gcovr summary"
        return row

    return list(
        await asyncio.gather(
            *(run_one(i, case) for i, case in enumerate(plan.cases, 1))
        )
    )
