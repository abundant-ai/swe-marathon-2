"""Strict 2-phase live A/B deterministic grader for opencode-rebuild.

Phase 1 (Gold): Runs every case TWICE on stock unmodified /opt/gold/bin/opencode
in root-only scratch directories (/run/verifier). Any component that varies
between Gold Run A and Gold Run B is marked unstable and excluded; if the
unstable fraction exceeds UNSTABLE_LIMIT (5%), raises EvaluationError.

Phase 2 (Submission): Runs every case on /app/rebuild/bin/opencode across
isolated unprivileged worker UIDs (10001/10003/10004/10005), comparing each
stable component against Gold's verified output. Equal-weight mean across all
16 families yields the deterministic score in [0.0, 1.0].
"""
from __future__ import annotations

import concurrent.futures
import json
import queue
import shutil
import threading
import time
from pathlib import Path
from typing import Any

from .compare import compare_component
from .contracts import EvaluationError
from .harness import SUB_WORKER_UIDS, kill_all_submission_users, reset_shared_paths
from .scenarios import execute_case

UNSTABLE_LIMIT = 0.05
SUB_WORK_ROOT = Path("/work")


def _stable_gold_components(
    run_a: dict[str, Any],
    run_b: dict[str, Any],
) -> tuple[dict[str, dict[str, Any]], list[str]]:
    """Keep only components identical across Gold Run A and Gold Run B.

    Args:
        run_a: Observable components from first gold run.
        run_b: Observable components from second gold run.

    Returns:
        Tuple of (stable_components_dict, list_of_unstable_component_names).
    """
    stable: dict[str, dict[str, Any]] = {}
    unstable: list[str] = []
    keys = sorted(k for k in set(run_a.keys()) | set(run_b.keys()) if k != "__meta__")
    for k in keys:
        if k not in run_a or k not in run_b:
            unstable.append(k)
            continue
        ca, cb = run_a[k], run_b[k]
        ok_ab, _ = compare_component(ca["value"], cb["value"], ca["kind"])
        ok_ba, _ = compare_component(cb["value"], ca["value"], cb["kind"])
        if ok_ab and ok_ba:
            stable[k] = ca
        else:
            unstable.append(k)
    return stable, unstable


def grade_all_cases(
    *,
    cases_path: Path,
    gold_bin: Path,
    sub_bin: Path,
    run_dir: Path,
    uid: int,
    workers: int,
    grade_timeout: float,
) -> tuple[float, dict[str, float], dict[str, Any]]:
    """Execute strict 2-phase A/B grading across all declared families.

    Args:
        cases_path: Path to root-only private cases.json manifest.
        gold_bin: Path to root-only stock /opt/gold/bin/opencode binary.
        sub_bin: Path to candidate /app/rebuild/bin/opencode binary.
        run_dir: Root-only scratch directory (/run/verifier).
        uid: Primary submission UID (10001).
        workers: Max concurrent workers (clamped to len(SUB_WORKER_UIDS)).
        grade_timeout: Total wall-clock budget in seconds for deterministic grading.

    Returns:
        Tuple of (deterministic_score, family_metrics_dict, detailed_report_dict).

    Raises:
        EvaluationError: If the manifest is empty/malformed, gold fails to stabilize
            above UNSTABLE_LIMIT, or any family has zero graded cases.
    """
    manifest = json.loads(cases_path.read_text(encoding="utf-8"))
    cases: list[dict[str, Any]] = manifest.get("cases", [])
    if not cases:
        raise EvaluationError(f"no cases found in {cases_path}")

    reset_shared_paths(run_dir, uid)
    deadline = time.time() + grade_timeout
    n_workers = max(1, min(workers, len(SUB_WORKER_UIDS)))

    # ---------------- Phase 1: Gold Run A & Gold Run B (root-only) ----------------
    gold_stable: dict[str, dict[str, dict[str, Any]]] = {}
    total_components = 0
    unstable_components = 0
    gold_diagnostics: list[dict[str, Any]] = []

    gold_abort = threading.Event()

    def _run_gold_pair(case: dict[str, Any]) -> tuple[str, dict[str, dict[str, Any]], list[str], bool]:
        cid = str(case["id"])
        if gold_abort.is_set():
            return cid, {}, [], False
        # Use identical canonical work root per run sequentially so path-bearing outputs match byte-for-byte
        canon_root = run_dir / "gold_canon" / cid
        for attempt in range(2):
            if gold_abort.is_set():
                return cid, {}, [], False
            ra = execute_case(case, [str(gold_bin)], canon_root, uid=None)
            shutil.rmtree(canon_root, ignore_errors=True)
            if gold_abort.is_set():
                return cid, {}, [], False
            rb = execute_case(case, [str(gold_bin)], canon_root, uid=None)
            shutil.rmtree(canon_root, ignore_errors=True)
            timed_out = bool(ra["__meta__"]["timed_out"] or rb["__meta__"]["timed_out"])
            stable, unstable = _stable_gold_components(ra, rb)
            if not timed_out and stable:
                return cid, stable, unstable, False
            if attempt == 0:
                continue
            return cid, stable, unstable, timed_out
        return cid, {}, [], True

    pool = concurrent.futures.ThreadPoolExecutor(max_workers=n_workers)
    try:
        futs = [pool.submit(_run_gold_pair, c) for c in cases]
        for fut in concurrent.futures.as_completed(futs):
            cid, stable, unstable, timed_out = fut.result()
            if timed_out:
                gold_abort.set()
                raise EvaluationError(f"gold timed out on case {cid!r}; refusing to build expectations from timeout sentinels")
            if not stable:
                gold_abort.set()
                raise EvaluationError(f"gold produced zero stable components on case {cid!r}; unstable={unstable}")
            gold_stable[cid] = stable
            total_components += len(stable) + len(unstable)
            unstable_components += len(unstable)
            if unstable:
                gold_diagnostics.append({"id": cid, "unstable": unstable, "timed_out": False})
    finally:
        pool.shutdown(wait=not gold_abort.is_set(), cancel_futures=True)

    if total_components == 0:
        raise EvaluationError("gold produced zero observable components")
    unstable_ratio = unstable_components / total_components
    if unstable_ratio > UNSTABLE_LIMIT:
        raise EvaluationError(
            f"gold stability check failed: {unstable_components}/{total_components} "
            f"({unstable_ratio:.1%}) unstable components exceed {UNSTABLE_LIMIT:.0%} limit; "
            f"sample={gold_diagnostics[:5]}"
        )

    # ---------------- Phase 2: Submission Execution (unprivileged UID slots) ----------------
    kill_all_submission_users()
    SUB_WORK_ROOT.mkdir(parents=True, exist_ok=True)
    slot_queue: queue.Queue[int] = queue.Queue()
    for slot_uid in SUB_WORKER_UIDS[:n_workers]:
        slot_queue.put(slot_uid)

    case_scores: dict[str, float] = {}
    case_reports: list[dict[str, Any]] = []

    def _run_sub_one(case: dict[str, Any]) -> dict[str, Any]:
        cid = str(case["id"])
        fam = str(case["family"])
        expected = gold_stable[cid]
        if not expected:
            return {"id": cid, "family": fam, "score": 0.0, "passed": 0, "total": 0, "skipped": True}
        if time.time() >= deadline:
            return {"id": cid, "family": fam, "score": 0.0, "passed": 0, "total": len(expected), "timed_out": True}

        slot_uid = slot_queue.get()
        slot_root = SUB_WORK_ROOT / f"slot_{slot_uid}" / cid
        try:
            sub_out = execute_case(case, [str(sub_bin)], slot_root, uid=slot_uid)
            timed_out = bool(sub_out["__meta__"]["timed_out"])
            rc_mismatch = False
            obs_passed = 0
            obs_total = 0
            all_passed = 0
            failures: list[str] = []
            for comp_name, gold_spec in expected.items():
                sub_spec = sub_out.get(comp_name)
                sub_val = sub_spec["value"] if isinstance(sub_spec, dict) else None
                ok, reason = compare_component(gold_spec["value"], sub_val, gold_spec["kind"])
                is_empty_stream_gate = (
                    gold_spec["kind"] == "text"
                    and isinstance(gold_spec["value"], str)
                    and gold_spec["value"] == ""
                    and (
                        comp_name in ("stderr", "stdout")
                        or comp_name.endswith("_default_stderr")
                        or comp_name.endswith("_default_stdout")
                    )
                )
                is_gate = (
                    comp_name == "rc"
                    or comp_name.endswith("_rc")
                    or comp_name.endswith(":rc")
                    or comp_name.endswith("_decoded_stdout_ok")
                    or comp_name.endswith(":restarted")
                    or comp_name.endswith(":old_port_closed")
                    or comp_name in (
                        "server_ready",
                        "server_substantive_ok",
                        "sse_content_type_ok",
                        "tui_llm_called",
                        "acp_stdout_framing_clean",
                        "webui_delivery_ok",
                    )
                    or is_empty_stream_gate
                )
                if ok:
                    all_passed += 1
                    if not is_gate:
                        obs_passed += 1
                else:
                    if is_gate:
                        rc_mismatch = True
                    failures.append(f"{comp_name}: {reason}")
                if not is_gate:
                    obs_total += 1
            total = obs_total if obs_total > 0 else len(expected)
            passed = obs_passed if obs_total > 0 else all_passed
            score = 0.0 if (timed_out or rc_mismatch) else (passed / total if total > 0 else 0.0)
            return {
                "id": cid,
                "family": fam,
                "score": round(score, 6),
                "passed": passed,
                "total": total,
                "timed_out": timed_out,
                "elapsed": sub_out["__meta__"]["elapsed"],
                "failures": failures[:8],
            }
        finally:
            shutil.rmtree(slot_root, ignore_errors=True)
            slot_queue.put(slot_uid)

    pool = concurrent.futures.ThreadPoolExecutor(max_workers=n_workers)
    completed_futs: set[concurrent.futures.Future[dict[str, Any]]] = set()
    timed_out_pool = False
    try:
        fut_to_case = {pool.submit(_run_sub_one, c): c for c in cases}
        rem = max(0.1, deadline - time.time())
        try:
            for fut in concurrent.futures.as_completed(fut_to_case, timeout=rem):
                completed_futs.add(fut)
                rec = fut.result()
                case_reports.append(rec)
                case_scores[rec["id"]] = rec["score"]
        except concurrent.futures.TimeoutError:
            timed_out_pool = True
            kill_all_submission_users()
            for fut, c in fut_to_case.items():
                if fut in completed_futs:
                    continue
                fut.cancel()
                cid = str(c["id"])
                fam = str(c["family"])
                exp = gold_stable[cid]
                case_reports.append(
                    {
                        "id": cid,
                        "family": fam,
                        "score": 0.0,
                        "passed": 0,
                        "total": len(exp),
                        "timed_out": True,
                    }
                )
                case_scores[cid] = 0.0
    finally:
        kill_all_submission_users()
        pool.shutdown(wait=not timed_out_pool, cancel_futures=True)

    # Aggregate equal-weight mean across families
    by_family: dict[str, list[float]] = {}
    for rec in case_reports:
        if rec.get("skipped"):
            continue
        by_family.setdefault(rec["family"], []).append(float(rec["score"]))

    expected_families = sorted({str(c["family"]) for c in cases})
    family_metrics: dict[str, float] = {}
    for fam in expected_families:
        scores = by_family.get(fam, [])
        if not scores:
            raise EvaluationError(f"family {fam!r} had zero graded cases")
        family_metrics[f"family/{fam}"] = sum(scores) / len(scores)

    deterministic = sum(family_metrics.values()) / len(family_metrics)
    report = {
        "deterministic": deterministic,
        "total_cases": len(cases),
        "total_components": total_components,
        "unstable_components": unstable_components,
        "unstable_ratio": round(unstable_ratio, 6),
        "gold_diagnostics": gold_diagnostics[:20],
        "families": {k.removeprefix("family/"): round(v, 6) for k, v in sorted(family_metrics.items())},
        "cases": sorted(case_reports, key=lambda r: (r["family"], r["id"])),
    }
    return deterministic, family_metrics, report
