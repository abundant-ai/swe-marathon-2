"""Unified 4-gate task QA orchestration: preflight, audit, review and calibration."""

from __future__ import annotations

import asyncio
import hashlib
import json
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from pydantic_ai.exceptions import AgentRunError, ModelAPIError, UserError

from cua_verifier.qa.agents import (
    AUDIT_INSTRUCTIONS,
    COVERAGE_INSTRUCTIONS,
    SESSION_INSTRUCTIONS,
    audit_verifier,
    discover_coverage,
    load_audit_result,
    load_coverage_result,
    load_session_result,
    missing_challenge_criteria,
    session_complete,
    visit_session,
)
from cua_verifier.qa.challenge import (
    compare_baseline,
    exercise,
    read_controls,
    summarize_calibration,
    task_run_config,
)
from cua_verifier.qa.desktop import (
    digest_paths,
    ensure_desktop_image,
    shared_exec_digest,
    write_snapshot,
)
from cua_verifier.qa.models import (
    AuditResult,
    Challenges,
    CoverageResult,
    Finding,
    Observation,
    PreflightResult,
    SessionResult,
    WorkflowItem,
)
from cua_verifier.qa.preflight import (
    git_diff_since,
    git_head,
    has_cua_rubric,
    run_preflight,
    task_file_hashes,
    verifier_code_files,
)
from cua_verifier.schema import Rubric, SessionSpec


@dataclass
class _RunConfig:
    task: Path
    task_name: str
    has_cua: bool
    rubric: Rubric | None
    target_sessions: list[SessionSpec]
    report_dir: Path
    revision: str
    git_head: str | None
    file_hashes: dict[str, str]
    shared_exec_sha: str
    params: dict[str, Any]
    model: str | None
    digest: str | None
    archive_path: Path | None
    cases: Path | None
    supplied_plan: Challenges | None
    baseline: Path | None
    selected: set[str] | None
    preflight_only: bool
    audit_only: bool
    review_only: bool
    calibrate_only: bool
    run_audit: bool
    run_review: bool
    run_calibration: bool
    preflight: PreflightResult
    deadline: float
    concurrency: int
    fresh: bool
    prior_raw: dict[str, Any] | None
    earlier_findings: list[Finding]


@dataclass
class _StageA:
    audit: AuditResult | None = None
    audit_error: str | None = None
    coverage: CoverageResult | None = None
    coverage_error: str | None = None
    sessions: dict[str, SessionResult] = field(default_factory=dict)
    session_dirs: dict[str, Path] = field(default_factory=dict)
    session_errors: dict[str, str] = field(default_factory=dict)
    proposed_plans: dict[str, list[Challenges]] = field(default_factory=dict)


def _short_hash(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()[:16]


def _append_challenge_plans(
    prior: list[Challenges], fresh: list[Challenges]
) -> list[Challenges]:
    """Preserve prior frozen plans and setups, disambiguating duplicate case_ids."""
    plans = list(prior)
    used_ids = {c.case_id for p in plans for c in p.cases}
    for plan in fresh:
        renamed = []
        for case in plan.cases:
            cid = case.case_id
            if cid in used_ids:
                cid = f"{case.criterion_id}/{cid}"
            suffix = 2
            while cid in used_ids:
                cid = f"{case.criterion_id}/{case.case_id}-{suffix}"
                suffix += 1
            used_ids.add(cid)
            renamed.append(case.model_copy(update={"case_id": cid}))
        plans.append(plan.model_copy(update={"cases": renamed}))
    return plans


def _write_json_atomic(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(content, encoding="utf-8")
    tmp.replace(path)


def _load_prior_report(report_dir: Path, task_name: str) -> dict[str, Any] | None:
    path = report_dir / "report.json"
    if not path.is_file():
        return None
    raw = json.loads(path.read_bytes())
    if not isinstance(raw, dict) or raw.get("task") != task_name:
        raise ValueError("Choose a separate --report directory for this task")
    return raw


def _is_audit_finding(item: Finding) -> bool:
    return item.stage == "audit" or (item.stage is None and item.id.startswith("AUD-"))


def _namespace_findings(
    source: str, items: list[Finding], known_ids: set[str]
) -> list[Finding]:
    """Namespace newly emitted review findings by reviewer/session so parallel IDs never collide."""
    return [
        item.model_copy(
            update={
                "id": item.id
                if (item.id in known_ids or "/" in item.id)
                else f"{source}/{item.id}",
                "stage": "review",
            }
        )
        for item in items
    ]


def _namespace_audit_findings(
    items: list[Finding], known_ids: set[str]
) -> list[Finding]:
    """Prefix newly emitted Gate 2 audit findings with AUD- while preserving known IDs."""
    return [
        item.model_copy(
            update={
                "id": item.id
                if (
                    item.id in known_ids or item.id.startswith("AUD-") or "/" in item.id
                )
                else f"AUD-{item.id}",
                "stage": "audit",
            }
        )
        for item in items
    ]


def _merge_findings(earlier: list[Finding], fresh: list[Finding]) -> list[Finding]:
    """Merge findings while preserving stronger severity (must_fix > warning) and open blockers."""
    merged: dict[str, Finding] = {}
    for item in fresh:
        prev = merged.get(item.id)
        if prev is None:
            merged[item.id] = item
            continue
        if prev.status == "open" and item.status == "fixed":
            continue
        if prev.severity == "must_fix" and item.severity == "warning":
            continue
        merged[item.id] = item
    for old in earlier:
        if old.severity != "must_fix":
            continue
        if old.id not in merged:
            merged[old.id] = old
        elif merged[old.id].severity == "warning" and not merged[old.id].retest:
            # Never allow silently downgrading an existing must_fix without retest evidence.
            merged[old.id] = merged[old.id].model_copy(update={"severity": "must_fix"})
    return sorted(
        merged.values(),
        key=lambda f: (f.status == "fixed", f.severity != "must_fix", f.id),
    )


def _enforce_workflow_findings(
    workflows: list[WorkflowItem], findings: list[Finding]
) -> list[Finding]:
    """Guarantee missing core workflows and unsupported demands block PASS; missing secondary stays a warning."""
    out = list(findings)
    for idx, item in enumerate(workflows, 1):
        if item.status not in ("missing", "unsupported"):
            continue
        is_missing = item.status == "missing"
        area = "coverage" if is_missing else "alignment"
        severity = (
            "warning" if is_missing and item.priority == "secondary" else "must_fix"
        )
        already_covered = any(
            f.status == "open"
            and (f.severity == "must_fix" or f.severity == severity)
            and f.area == area
            and item.workflow.casefold() in f"{f.title} {f.evidence}".casefold()
            for f in out
        )
        if already_covered:
            continue
        out.append(
            Finding(
                id=f"coverage/{'missing' if is_missing else 'unsupported'}-{idx}",
                area=area,
                severity=severity,
                title=(
                    f"Missing check for {item.workflow}"
                    if is_missing
                    else f"Unsupported graded demand: {item.workflow}"
                ),
                evidence=f"{item.area}: {item.evidence}",
                fix=(
                    "Add a CUA criterion or deterministic test verifying this workflow."
                    if is_missing
                    else "Document this requirement in instruction.md or remove the check."
                ),
                stage="review",
            )
        )
    return _merge_findings([], out)


def _audit_diff_context(
    task: Path,
    prior_raw: dict[str, Any] | None,
    current_hashes: dict[str, str],
    *,
    fresh: bool,
) -> tuple[str, str | None, list[str], str]:
    """Build (retest_mode, prior_revision, changed_files, diff_excerpt) for Gate 2."""
    if fresh or not prior_raw:
        return "full", None, [], ""
    prior_git = prior_raw.get("git_head")
    prior_rev = prior_git if isinstance(prior_git, str) else prior_raw.get("revision")
    changed, excerpt = git_diff_since(
        task, prior_git if isinstance(prior_git, str) else None
    )
    prior_hashes = prior_raw.get("file_hashes")
    if isinstance(prior_hashes, dict):
        hash_changed = sorted(
            path
            for path in (set(prior_hashes) | set(current_hashes))
            if prior_hashes.get(path) != current_hashes.get(path)
        )
        if hash_changed:
            changed = sorted(set(changed) | set(hash_changed))
    return (
        "diff_scoped",
        prior_rev if isinstance(prior_rev, str) else None,
        changed,
        excerpt,
    )


def _summarize_sessions(cfg: _RunConfig, stage_a: _StageA) -> list[dict[str, Any]]:
    rows = []
    for session in cfg.target_sessions:
        item = stage_a.sessions.get(session.id)
        s_dir = stage_a.session_dirs.get(session.id)
        cids = [c.id for c in session.criteria]
        done = (
            {e.criterion_id for e in item.output.effects if e.complete}
            if item
            else set()
        )
        missing = [cid for cid in cids if cid not in done]
        rel = (
            str(s_dir.relative_to(cfg.report_dir)) if s_dir and s_dir.exists() else None
        )
        rows.append(
            {
                "id": session.id,
                "total": len(cids),
                "exercised": len(cids) - len(missing),
                "missing": missing,
                "evidence": f"{rel}/visit.json" if item and rel else None,
                "log": f"{rel}/attempt.jsonl"
                if s_dir and (s_dir / "attempt.jsonl").is_file() and rel
                else None,
                "detail": stage_a.session_errors.get(session.id)
                or (item.output.notes if item else "Not run"),
                "effects": [
                    {
                        **e.model_dump(),
                        "file": f"{rel}/{item.actions[e.frame - 1]['file']}"
                        if rel
                        else None,
                    }
                    for e in item.output.effects
                ]
                if item
                else [],
            }
        )
    return rows


async def _run_stage_a(cfg: _RunConfig) -> _StageA:
    """Run Gate 2 (verifier code audit) and Gate 3 (coverage + CUA reference sessions) in parallel."""
    if not cfg.model:
        raise ValueError("Provide --model (or CUA_QA_MODEL) to run QA review")

    stage_a = _StageA()
    total_left = max(1, int(cfg.deadline - time.monotonic()))
    stage_a_seconds = (
        total_left
        if not cfg.run_calibration or not cfg.digest
        else min(total_left, max(15, int(total_left * 0.6)))
    )
    stage_a_deadline = time.monotonic() + stage_a_seconds
    earlier_review = [f for f in cfg.earlier_findings if not _is_audit_finding(f)]
    earlier_audit = [f for f in cfg.earlier_findings if _is_audit_finding(f)]
    shared_ctx = {
        "previous_findings": [f.model_dump() for f in earlier_review],
        "previous_coverage_summary": (cfg.prior_raw or {}).get("coverage_summary"),
    }
    audit_prompt_hash = _short_hash(AUDIT_INSTRUCTIONS)
    cov_prompt = _short_hash(COVERAGE_INSTRUCTIONS)
    ses_prompt = _short_hash(SESSION_INSTRUCTIONS)

    async def run_audit_job() -> None:
        assert cfg.model is not None
        audit_key = _short_hash(
            {
                "revision": cfg.revision,
                "model": cfg.model,
                "prompt": audit_prompt_hash,
            }
        )
        audit_dir = cfg.report_dir / "audit" / audit_key
        audit_file = audit_dir / "audit.json"
        if not cfg.fresh and (cached := load_audit_result(audit_file)) is not None:
            stage_a.audit = cached
            return
        retest_mode, prior_rev, changed_files, diff_excerpt = _audit_diff_context(
            cfg.task, cfg.prior_raw, cfg.file_hashes, fresh=cfg.fresh
        )
        budget = max(1, int(stage_a_deadline - time.monotonic()))
        print(
            f"Verifier audit · {retest_mode} · {budget}s",
            file=sys.stderr,
        )
        audit_ctx = {
            "retest_mode": retest_mode,
            "prior_revision": prior_rev,
            "prior_findings": [f.model_dump() for f in earlier_audit],
            "changed_files": changed_files,
            "diff_excerpt": diff_excerpt,
            "verifier_files": [
                p.relative_to(cfg.task).as_posix()
                for p in verifier_code_files(cfg.task)
            ],
        }
        try:
            result = await audit_verifier(
                cfg.model, cfg.task, audit_dir, audit_ctx, budget
            )
        except (UserError, ModelAPIError) as exc:
            stage_a.audit_error = (
                f"Auditor unavailable ({type(exc).__name__}). Check model and login."
            )
        except TimeoutError:
            stage_a.audit_error = "Verifier audit timed out. Rerun with more --minutes."
        except AgentRunError as exc:
            stage_a.audit_error = f"Verifier audit stopped: {type(exc).__name__}"
        else:
            stage_a.audit = result
            _write_json_atomic(audit_file, result.model_dump_json(indent=2))

    async def run_coverage_job() -> None:
        assert cfg.model is not None
        cov_key = _short_hash(
            {
                "image": cfg.digest or "static",
                "revision": cfg.revision,
                "rubric_sha": cfg.rubric.sha256 if cfg.rubric else "cli-only",
                "model": cfg.model,
                "prompt": cov_prompt,
            }
        )
        cov_dir = cfg.report_dir / "coverage" / cov_key
        cov_file = cov_dir / "coverage.json"
        if not cfg.fresh and (cached := load_coverage_result(cov_file)) is not None:
            stage_a.coverage = cached
            return
        budget = max(1, int(stage_a_deadline - time.monotonic()))
        print(
            f"Coverage discovery · {'desktop' if cfg.digest else 'static'} · {budget}s",
            file=sys.stderr,
        )
        try:
            result = await discover_coverage(
                cfg.model,
                cfg.task,
                cfg.rubric,
                cov_dir,
                shared_ctx,
                budget,
                archive_path=cfg.archive_path,
                digest=cfg.digest,
            )
        except (UserError, ModelAPIError) as exc:
            stage_a.coverage_error = (
                f"Reviewer unavailable ({type(exc).__name__}). Check model and login."
            )
        except TimeoutError:
            stage_a.coverage_error = (
                "Coverage discovery timed out. Rerun with more --minutes."
            )
        except AgentRunError as exc:
            stage_a.coverage_error = f"Coverage discovery stopped: {type(exc).__name__}"
        else:
            stage_a.coverage = result
            _write_json_atomic(cov_file, result.model_dump_json(indent=2))

    require_bash = (cfg.task / "tests/cua/cua_stage.sh").is_file() and (
        "--enable-bash"
        in (cfg.task / "tests/cua/cua_stage.sh").read_text(
            encoding="utf-8", errors="replace"
        )
    )
    sem = asyncio.Semaphore(max(1, cfg.concurrency))

    async def run_session_job(index: int, session: SessionSpec) -> None:
        assert (
            cfg.archive_path is not None
            and cfg.digest is not None
            and cfg.model is not None
        )
        s_key = _short_hash(
            {
                "image": cfg.digest,
                "shared_exec_sha": cfg.shared_exec_sha,
                "session_sha": Rubric(sessions=[session]).sha256,
                "params": cfg.params,
                "model": cfg.model,
                "prompt": ses_prompt,
            }
        )
        s_dir = cfg.report_dir / "sessions" / f"{index:02d}-{s_key}"
        s_file = s_dir / "visit.json"
        stage_a.session_dirs[session.id] = s_dir
        need_challenges = cfg.run_calibration and cfg.supplied_plan is None
        prior = None if cfg.fresh else load_session_result(s_file)
        prior_plans_for_session = prior.challenges if prior else []
        missing_ch = (
            missing_challenge_criteria(session, prior_plans_for_session)
            if need_challenges
            else []
        )
        if prior is not None:
            stage_a.sessions[session.id] = prior
            if prior.challenges:
                stage_a.proposed_plans[session.id] = list(prior.challenges)
            if session_complete(session, prior, need_challenges=need_challenges):
                return

        async with sem:
            left = int(stage_a_deadline - time.monotonic())
            if left < 15:
                stage_a.session_errors[session.id] = "Waiting for review budget"
                return
            share = (left * max(1, cfg.concurrency)) // max(1, len(cfg.target_sessions))
            per_session = max(15, min(left, max(240, share)))
            print(
                f"Reference session {index}/{len(cfg.target_sessions)} · {session.id} · {per_session}s",
                file=sys.stderr,
            )
            ctx = {
                **shared_ctx,
                "previous_notes": prior.output.notes if prior else None,
                "missing_challenge_criteria": missing_ch,
                "existing_challenges": (
                    [p.model_dump() for p in prior_plans_for_session]
                    if prior_plans_for_session
                    else None
                ),
            }
            try:
                result = await visit_session(
                    cfg.model,
                    session,
                    cfg.archive_path,
                    cfg.digest,
                    s_dir,
                    ctx,
                    per_session,
                    allow_propose=need_challenges and bool(missing_ch),
                    require_bash=require_bash,
                )
            except (UserError, ModelAPIError) as exc:
                stage_a.session_errors[session.id] = (
                    f"Reviewer unavailable ({type(exc).__name__}). Check model and login."
                )
                return
            except TimeoutError:
                stage_a.session_errors[session.id] = (
                    "Session timed out. See attempt.jsonl and rerun to resume."
                )
                return
            except AgentRunError as exc:
                stage_a.session_errors[session.id] = (
                    f"Session stopped: {type(exc).__name__}"
                )
                return
            merged_plans = _append_challenge_plans(
                prior_plans_for_session, result.challenges
            )
            if merged_plans:
                result = result.model_copy(update={"challenges": merged_plans})
                stage_a.proposed_plans[session.id] = merged_plans
            stage_a.sessions[session.id] = result
            _write_json_atomic(s_file, result.model_dump_json(indent=2))

    jobs = []
    if cfg.run_audit:
        jobs.append(run_audit_job())
    if cfg.run_review:
        if not (cfg.selected and cfg.digest):
            jobs.append(run_coverage_job())
        if cfg.has_cua and cfg.digest:
            jobs.extend(
                run_session_job(i, s) for i, s in enumerate(cfg.target_sessions, 1)
            )
    if jobs:
        await asyncio.gather(*jobs)
    return stage_a


async def _run_stage_b(
    cfg: _RunConfig, proposed_plans: dict[str, list[Challenges]]
) -> tuple[list[Observation], str | None]:
    """Score saved controls or execute working/defective/injection variants in parallel."""
    rows: list[Observation] = []
    error: str | None = None
    if cfg.rubric is None:
        return rows, None
    if cfg.cases is not None:
        try:
            rows.extend(
                read_controls(cfg.task, cfg.cases, expected_params=cfg.params or None)
            )
        except (OSError, ValueError) as exc:
            error = str(exc)

    plans = (
        [cfg.supplied_plan]
        if cfg.supplied_plan is not None
        else []
        if cfg.cases is not None
        else [
            plan for s in cfg.target_sessions for plan in proposed_plans.get(s.id, [])
        ]
    )
    if cfg.selected:
        filtered: list[Challenges] = []
        for plan in plans:
            scoped_cases = [c for c in plan.cases if c.criterion_id in cfg.selected]
            if scoped_cases:
                filtered.append(plan.model_copy(update={"cases": scoped_cases}))
        plans = filtered
    if not plans:
        return rows, error
    if not cfg.digest or cfg.archive_path is None:
        return rows, "Running challenge variants requires --reference-image"
    if not cfg.model:
        return rows, "Running challenge variants requires --model"

    cal_sem = asyncio.Semaphore(max(1, cfg.concurrency))
    run_cfg = task_run_config(cfg.task)

    async def run_plan(plan: Challenges) -> list[Observation]:
        nonlocal error
        assert cfg.rubric is not None
        try:
            return await exercise(
                plan,
                cfg.rubric,
                cfg.archive_path,
                cfg.digest,
                cfg.shared_exec_sha,
                cfg.model,
                cfg.report_dir,
                cfg.deadline,
                cfg.params,
                concurrency=cfg.concurrency,
                semaphore=cal_sem,
                fresh=cfg.fresh,
                run_config=run_cfg,
            )
        except ValueError as exc:
            error = str(exc)
            return []

    for batch in await asyncio.gather(*(run_plan(p) for p in plans)):
        rows.extend(batch)
    return rows, error


def _build_report(
    cfg: _RunConfig,
    stage_a: _StageA,
    cal_rows: list[Observation],
    cal_error: str | None,
) -> dict[str, Any]:
    """Merge all 4 independent gates and compute overall status."""
    known_ids = {f.id for f in cfg.earlier_findings}
    earlier_audit = [f for f in cfg.earlier_findings if _is_audit_finding(f)]
    earlier_review = [f for f in cfg.earlier_findings if not _is_audit_finding(f)]

    fresh_audit = (
        _namespace_audit_findings(stage_a.audit.output.findings, known_ids)
        if stage_a.audit
        else []
    )
    audit_findings = _merge_findings(earlier_audit, fresh_audit)

    fresh_review: list[Finding] = []
    if stage_a.coverage:
        fresh_review.extend(
            _namespace_findings("coverage", stage_a.coverage.output.findings, known_ids)
        )
    for sid, item in stage_a.sessions.items():
        fresh_review.extend(_namespace_findings(sid, item.output.findings, known_ids))
    review_findings = _merge_findings(earlier_review, fresh_review)
    workflows = stage_a.coverage.output.workflows if stage_a.coverage else []
    if workflows:
        review_findings = _enforce_workflow_findings(workflows, review_findings)

    findings = _merge_findings([], audit_findings + review_findings)

    sessions_summary = (
        _summarize_sessions(cfg, stage_a) if cfg.run_review and cfg.has_cua else []
    )
    source_coverage = [
        m.model_dump()
        for m in (
            (stage_a.coverage.source_coverage if stage_a.coverage else [])
            + [m for row in cal_rows for m in row.source]
        )
    ]

    # Gate 1: Preflight
    preflight_status = cfg.preflight.status

    # Gate 2: Audit
    open_audit_must_fix = [
        f for f in audit_findings if f.status == "open" and f.severity == "must_fix"
    ]
    if not cfg.run_audit:
        audit_status = "SKIPPED"
    elif stage_a.audit_error is not None or stage_a.audit is None:
        audit_status = "INCOMPLETE"
    elif open_audit_must_fix:
        audit_status = "FAIL"
    else:
        audit_status = "PASS"

    # Gate 3: Review (coverage + CUA sessions)
    open_review_must_fix = [
        f for f in review_findings if f.status == "open" and f.severity == "must_fix"
    ]
    if not cfg.run_review:
        review_status = "SKIPPED"
    elif open_review_must_fix:
        review_status = "FAIL"
    elif (
        (not (cfg.selected and cfg.digest) and stage_a.coverage is None)
        or stage_a.coverage_error is not None
        or (
            cfg.has_cua
            and cfg.digest
            and any(s["missing"] or s["evidence"] is None for s in sessions_summary)
        )
    ):
        review_status = "INCOMPLETE"
    else:
        review_status = "PASS"

    # Gate 4: Calibration
    calibration_summary: dict[str, Any] | None = None
    if not cfg.run_calibration and not cal_rows and cal_error is None:
        calibration_status = "SKIPPED"
    elif cal_error is not None:
        calibration_status = "INCOMPLETE"
        calibration_summary = {"status": "INCOMPLETE", "error": cal_error, "cases": []}
    elif cfg.rubric is None:
        calibration_status = "SKIPPED"
    elif not cal_rows:
        calibration_status = "INCOMPLETE"
        calibration_summary = summarize_calibration(cfg.rubric, [], cfg.selected)
    else:
        try:
            calibration_summary = summarize_calibration(
                cfg.rubric, cal_rows, cfg.selected
            )
            if cfg.baseline is not None:
                calibration_summary["before"] = compare_baseline(
                    cfg.baseline, calibration_summary, cfg.rubric, cfg.task_name
                )
            calibration_status = calibration_summary["status"]
        except (OSError, TypeError, ValueError) as exc:
            calibration_status = "INCOMPLETE"
            calibration_summary = {
                "status": "INCOMPLETE",
                "error": str(exc),
                "cases": [],
            }

    active = [
        s
        for s in (preflight_status, audit_status, review_status, calibration_status)
        if s != "SKIPPED"
    ]
    full_run = not (
        cfg.preflight_only or cfg.audit_only or cfg.review_only or cfg.calibrate_only
    )
    missing_desktop = full_run and cfg.has_cua and cfg.digest is None
    if "FAIL" in active:
        overall = "FAIL"
    elif active and all(s == "PASS" for s in active) and not missing_desktop:
        overall = "PASS"
    else:
        overall = "INCOMPLETE"
    error_note = (
        "Desktop evidence required for full PASS (pass --reference-image or run --review-only)."
        if missing_desktop
        and overall == "INCOMPLETE"
        and all(s == "PASS" for s in active)
        else None
    )
    return {
        "task": cfg.task_name,
        "task_kind": "cua" if cfg.has_cua else "cli",
        "revision": cfg.revision,
        "git_head": cfg.git_head,
        "file_hashes": cfg.file_hashes,
        "params": cfg.params,
        "model": cfg.model,
        "image": cfg.digest,
        "scoped": bool(cfg.selected),
        "selected_criteria": sorted(cfg.selected) if cfg.selected else [],
        "overall": overall,
        "preflight_status": preflight_status,
        "audit_status": audit_status,
        "review_status": review_status,
        "review_mode": (
            None if not cfg.run_review else ("desktop" if cfg.digest else "static")
        ),
        "calibration_status": calibration_status,
        "error": error_note,
        "lint_error": None,
        "preflight": cfg.preflight.model_dump(),
        "audit_error": stage_a.audit_error,
        "audit_summary": stage_a.audit.output.summary if stage_a.audit else None,
        "coverage_error": stage_a.coverage_error,
        "coverage_summary": (
            stage_a.coverage.output.summary if stage_a.coverage else None
        ),
        "workflows": [w.model_dump() for w in workflows],
        "sessions": sessions_summary,
        "source_coverage": source_coverage,
        "findings": [f.model_dump() for f in findings],
        "calibration": calibration_summary,
        "proposed_challenges": {
            k: [p.model_dump() for p in plans]
            for k, plans in stage_a.proposed_plans.items()
        },
    }


async def run_qa(
    task: Path,
    rubric: Rubric | None,
    report_dir: Path,
    *,
    lint_error: str | None = None,
    model: str | None = None,
    image: str | None = None,
    params: dict[str, Any] | None = None,
    cases: Path | None = None,
    challenges_path: Path | None = None,
    baseline: Path | None = None,
    selected: set[str] | None = None,
    preflight_only: bool = False,
    audit_only: bool = False,
    review_only: bool = False,
    calibrate_only: bool = False,
    minutes: int = 30,
    concurrency: int = 3,
    fresh: bool = False,
) -> dict[str, Any]:
    """Run unified 4-gate task QA (preflight, audit, review, calibration)."""
    task_name = task.resolve().name
    if any(
        report_dir.resolve().is_relative_to((task / folder).resolve())
        for folder in ("tests", "checks", "environment", "solution")
    ):
        raise ValueError(
            "Choose a report directory outside tests, checks, environment and solution"
        )
    report_dir.mkdir(parents=True, exist_ok=True)
    prior_raw = _load_prior_report(report_dir, task_name)
    earlier_findings = [
        Finding.model_validate(f)
        for f in (prior_raw or {}).get("findings", [])
        if isinstance(f, dict) and f.get("status") == "open"
    ]
    prior_plans: dict[str, list[Challenges]] = {}
    for sid, raw_plans in (prior_raw or {}).get("proposed_challenges", {}).items():
        if isinstance(raw_plans, list):
            prior_plans[sid] = [
                Challenges.model_validate(p) for p in raw_plans if isinstance(p, dict)
            ]
        elif isinstance(raw_plans, dict):
            prior_plans[sid] = [Challenges.model_validate(raw_plans)]

    has_cua = rubric is not None or lint_error is not None or has_cua_rubric(task)
    if calibrate_only:
        preflight = PreflightResult(status="SKIPPED", checks=[])
    else:
        preflight, rubric, lint_error = await asyncio.to_thread(
            run_preflight,
            task,
            params=params,
            rubric=rubric,
            lint_error=lint_error,
        )

    cur_git_head = git_head(task)
    try:
        revision = digest_paths(task)
        cur_file_hashes = task_file_hashes(task)
    except (OSError, ValueError) as exc:
        if preflight_only:
            return {
                "task": task_name,
                "task_kind": "cua" if has_cua else "cli",
                "revision": "blocked",
                "git_head": cur_git_head,
                "file_hashes": {},
                "params": params or {},
                "model": model,
                "image": None,
                "scoped": bool(selected),
                "selected_criteria": sorted(selected) if selected else [],
                "overall": "INCOMPLETE",
                "preflight_status": preflight.status,
                "audit_status": "SKIPPED",
                "review_status": "SKIPPED",
                "review_mode": None,
                "calibration_status": "SKIPPED",
                "error": str(exc),
                "lint_error": lint_error,
                "preflight": preflight.model_dump(),
                "audit_error": None,
                "audit_summary": None,
                "coverage_error": None,
                "coverage_summary": None,
                "findings": [f.model_dump() for f in earlier_findings],
                "workflows": [],
                "sessions": [],
                "source_coverage": [],
                "calibration": None,
                "proposed_challenges": {
                    k: [p.model_dump() for p in plans]
                    for k, plans in prior_plans.items()
                },
            }
        revision = "invalid" if (has_cua and rubric is None) else "blocked"
        cur_file_hashes = {}

    if preflight_only:
        return {
            "task": task_name,
            "task_kind": "cua" if has_cua else "cli",
            "revision": revision,
            "git_head": cur_git_head,
            "file_hashes": cur_file_hashes,
            "params": params or {},
            "model": model,
            "image": None,
            "scoped": bool(selected),
            "selected_criteria": sorted(selected) if selected else [],
            "overall": preflight.status,
            "preflight_status": preflight.status,
            "audit_status": "SKIPPED",
            "review_status": "SKIPPED",
            "review_mode": None,
            "calibration_status": "SKIPPED",
            "error": None,
            "lint_error": lint_error,
            "preflight": preflight.model_dump(),
            "audit_error": None,
            "audit_summary": None,
            "coverage_error": None,
            "coverage_summary": None,
            "findings": [f.model_dump() for f in earlier_findings],
            "workflows": [],
            "sessions": [],
            "source_coverage": [],
            "calibration": None,
            "proposed_challenges": {
                k: [p.model_dump() for p in plans] for k, plans in prior_plans.items()
            },
        }

    if has_cua and rubric is None:
        return {
            "task": task_name,
            "task_kind": "cua",
            "revision": "invalid",
            "git_head": cur_git_head,
            "file_hashes": cur_file_hashes,
            "scoped": bool(selected),
            "selected_criteria": sorted(selected) if selected else [],
            "overall": "FAIL",
            "preflight_status": preflight.status,
            "audit_status": "SKIPPED",
            "review_status": "FAIL",
            "calibration_status": "SKIPPED",
            "lint_error": lint_error or "Invalid rubric",
            "preflight": preflight.model_dump(),
            "audit_error": None,
            "audit_summary": None,
            "findings": [f.model_dump() for f in earlier_findings],
            "workflows": [],
            "sessions": [],
            "source_coverage": [],
            "calibration": None,
            "proposed_challenges": {
                k: [p.model_dump() for p in plans] for k, plans in prior_plans.items()
            },
        }

    has_verifier = bool(verifier_code_files(task))
    run_audit = (not calibrate_only) and (audit_only or (has_verifier and not selected))
    run_review = not calibrate_only and not audit_only
    run_calibration = (
        not audit_only
        and not review_only
        and (has_cua or cases is not None or challenges_path is not None)
    )

    def _blocked_report(message: str, *, rev: str = "blocked") -> dict[str, Any]:
        return {
            "task": task_name,
            "task_kind": "cua" if has_cua else "cli",
            "revision": rev,
            "git_head": cur_git_head,
            "file_hashes": cur_file_hashes,
            "params": params or {},
            "model": model,
            "image": None,
            "scoped": bool(selected),
            "selected_criteria": sorted(selected) if selected else [],
            "overall": "INCOMPLETE",
            "preflight_status": preflight.status,
            "audit_status": "INCOMPLETE" if run_audit else "SKIPPED",
            "review_status": "INCOMPLETE" if run_review else "SKIPPED",
            "review_mode": (
                None if not run_review else ("desktop" if image else "static")
            ),
            "calibration_status": "INCOMPLETE" if run_calibration else "SKIPPED",
            "error": message,
            "lint_error": None,
            "preflight": preflight.model_dump(),
            "audit_error": None,
            "audit_summary": None,
            "coverage_error": None,
            "coverage_summary": None,
            "findings": [f.model_dump() for f in earlier_findings],
            "workflows": [],
            "sessions": [],
            "source_coverage": [],
            "calibration": None,
            "proposed_challenges": {
                k: [p.model_dump() for p in plans] for k, plans in prior_plans.items()
            },
        }

    if not has_cua and (
        calibrate_only or selected or cases is not None or challenges_path is not None
    ):
        return _blocked_report(
            "Task has no CUA rubric under tests/cua/ (CLI-only task)"
        )

    if (
        rubric is not None
        and selected
        and (unknown := selected - {c.id for c in rubric.criteria})
    ):
        return _blocked_report(f"Unknown criteria: {sorted(unknown)}")

    target_sessions = (
        [
            (
                s.model_copy(
                    update={"criteria": [c for c in s.criteria if c.id in selected]}
                )
                if selected
                else s
            )
            for s in rubric.sessions
            if not selected or any(c.id in selected for c in s.criteria)
        ]
        if rubric is not None
        else []
    )
    if (
        run_calibration
        and cases is None
        and (image is not None or challenges_path is not None)
    ):
        unrendered = [s.id for s in target_sessions if "{P:" in s.model_dump_json()]
        if unrendered:
            shown = ", ".join(unrendered[:6])
            more = f" (+{len(unrendered) - 6} more)" if len(unrendered) > 6 else ""
            return _blocked_report(
                f"Sessions need rendered parameters (pass --params JSON_OR_FILE or use --review-only): {shown}{more}"
            )

    try:
        revision = digest_paths(task)
        supplied_plan = (
            Challenges.model_validate_json(challenges_path.read_bytes())
            if challenges_path
            else None
        )
        if (run_audit or run_review) and not model:
            raise ValueError("Provide --model (or CUA_QA_MODEL) to run QA review")
        digest = ensure_desktop_image(image) if image else None
    except (OSError, ValueError) as exc:
        return _blocked_report(str(exc))

    with TemporaryDirectory(prefix="cua-qa-snap-") as snap_dir:
        archive_path = (
            write_snapshot(task, Path(snap_dir) / "task.tar") if digest else None
        )
        cfg = _RunConfig(
            task=task,
            task_name=task_name,
            has_cua=has_cua,
            rubric=rubric,
            target_sessions=target_sessions,
            report_dir=report_dir,
            revision=revision,
            git_head=cur_git_head,
            file_hashes=cur_file_hashes,
            shared_exec_sha=shared_exec_digest(task),
            params=params or {},
            model=model,
            digest=digest,
            archive_path=archive_path,
            cases=cases,
            supplied_plan=supplied_plan,
            baseline=baseline,
            selected=selected,
            preflight_only=preflight_only,
            audit_only=audit_only,
            review_only=review_only,
            calibrate_only=calibrate_only,
            run_audit=run_audit,
            run_review=run_review,
            run_calibration=run_calibration,
            preflight=preflight,
            deadline=time.monotonic() + minutes * 60,
            concurrency=concurrency,
            fresh=fresh,
            prior_raw=prior_raw,
            earlier_findings=earlier_findings,
        )
        reuse_plans = (
            not fresh
            and prior_raw is not None
            and prior_raw.get("revision") == revision
            and (prior_raw.get("params") or {}) == cfg.params
            and prior_raw.get("image") == digest
        )
        stage_a = (
            _StageA(proposed_plans=dict(prior_plans) if reuse_plans else {})
            if not (run_audit or run_review)
            else await _run_stage_a(cfg)
        )
        cal_rows, cal_error = (
            ([], None)
            if not run_calibration
            else await _run_stage_b(cfg, stage_a.proposed_plans)
        )
    return _build_report(cfg, stage_a, cal_rows, cal_error)
