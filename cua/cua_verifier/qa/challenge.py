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
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any

from cua_verifier.desktop import DesktopSession
from cua_verifier.executor import (
    CuaInfraError,
    Policy,
    RetryPolicy,
    run_cua,
    write_reward_outputs,
)
from cua_verifier.explorer import PydanticAiExplorer
from cua_verifier.judge import MultimodalJudge
from cua_verifier.qa.desktop import (
    CAPTURE,
    DISPLAY,
    DISPLAY_HEIGHT,
    DISPLAY_START,
    DISPLAY_WIDTH,
    DesktopExec,
    desktop,
    is_valid_png,
)
from cua_verifier.qa.models import (
    Challenges,
    Control,
    Label,
    Observation,
    SourceMeasure,
    Variant,
    source_counts,
)
from cua_verifier.schema import CuaReport, Rubric, SessionSpec, lint_task
from cua_verifier.session import (
    MAX_BASH_OUTPUT_BYTES,
    USER_PATH,
    BashPolicy,
    BashResult,
    parse_blocked_patterns,
    truncate_bash_output,
)
from cua_verifier.target import AppTarget, TargetResetError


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
        raise TypeError("Baseline must be a prior task-qa report.json")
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


_SHELL_ASSIGN_RE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)=(.+)$")
_SHELL_VAR_RE = re.compile(
    r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}|\$([A-Za-z_][A-Za-z0-9_]*)"
)


def _expand_shell_vars(value: str, vars_map: dict[str, str]) -> str:
    """Expand known $VAR / ${VAR} / ${VAR:-default} references without executing shell code."""

    def _replace(match: re.Match[str]) -> str:
        name = match.group(1) or match.group(3)
        default = match.group(2)
        if name in vars_map:
            return vars_map[name]
        if default is not None:
            return _expand_shell_vars(default, vars_map)
        return match.group(0)

    return _SHELL_VAR_RE.sub(_replace, value)


def _iter_stage_commands(raw_text: str) -> list[str]:
    """Return logical non-comment shell lines from ``tests/cua/cua_stage.sh``.

    Skips full-line ``#`` comments before joining backslash continuations so a
    trailing backslash inside a comment cannot swallow the following command.

    Args:
        raw_text: Raw contents of ``tests/cua/cua_stage.sh``.

    Returns:
        Non-empty logical shell lines with full-line comments omitted.
    """
    commands: list[str] = []
    buf: list[str] = []
    for raw_line in raw_text.splitlines():
        if not buf and (not raw_line.strip() or raw_line.lstrip().startswith("#")):
            continue
        if raw_line.endswith("\\") and not raw_line.endswith("\\\\"):
            buf.append(raw_line[:-1])
        else:
            buf.append(raw_line)
            joined = " ".join(part.strip() for part in buf if part.strip())
            if joined:
                commands.append(joined)
            buf = []
    if buf:
        joined = " ".join(part.strip() for part in buf if part.strip())
        if joined:
            commands.append(joined)
    return commands


def _cua_verify_run_tokens(line: str) -> list[str] | None:
    """Return shell tokens after ``cua-verify run`` when ``line`` invokes it.

    Uses ``shlex.split(..., comments=True)`` so inline ``#`` comments and
    quoted strings mentioning ``cua-verify run`` return ``None``.

    Args:
        line: Logical shell line from ``_iter_stage_commands``.

    Returns:
        Tokens following ``cua-verify run`` on the command, or ``None`` if the
        line does not invoke ``cua-verify run``.

    Raises:
        ValueError: ``line`` matches ``cua-verify run`` but cannot be tokenized.
    """
    if not re.search(r"cua-verify\s+run\b", line):
        return None
    tokens = shlex.split(line, comments=True)
    for idx in range(len(tokens) - 1):
        cmd = tokens[idx]
        if (cmd == "cua-verify" or cmd.endswith("/cua-verify")) and tokens[
            idx + 1
        ] == "run":
            return tokens[idx + 2 :]
    return None


def _parse_stage_shell_vars(raw_text: str, stage_container_dir: str) -> dict[str, str]:
    """Collect simple top-level scalar shell variables defined before cua-verify run."""
    vars_map: dict[str, str] = {"here": stage_container_dir}
    for line in _iter_stage_commands(raw_text):
        try:
            if _cua_verify_run_tokens(line) is not None:
                break
        except ValueError:
            continue
        match = _SHELL_ASSIGN_RE.match(line)
        if not match:
            continue
        name, rhs = match.group(1), match.group(2).strip()
        if "dirname" in rhs and "$0" in rhs:
            vars_map[name] = stage_container_dir
            continue
        if "`" in rhs or "$(" in rhs:
            continue
        try:
            parts = shlex.split(rhs, comments=True)
        except ValueError:
            continue
        if len(parts) != 1:
            continue
        val = parts[0]
        if not (rhs.startswith("'") and "'" in rhs[1:]):
            val = _expand_shell_vars(val, vars_map)
        if "$" not in val:
            vars_map[name] = val
    return vars_map


@dataclass(frozen=True)
class TaskRunConfig:
    """Task-level CUA execution settings parsed from tests/cua/cua_stage.sh."""

    policy: Policy = field(default_factory=Policy)
    judge_output_max_chars: int = BashPolicy.judge_output_max_chars
    max_judge_shots: int = 16
    include_explorer_report: bool = False
    reset_cmd: str | None = None
    has_stage_script: bool = False
    enable_bash: bool = False
    bash_user: str | None = None
    block_patterns: tuple[str, ...] = ()
    judge_output_patterns: tuple[str, ...] = ()
    policy_error: str | None = None

    def cache_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable snapshot of all cache-relevant execution settings."""
        data = asdict(self)
        data["block_patterns"] = list(self.block_patterns)
        data["judge_output_patterns"] = list(self.judge_output_patterns)
        return data


def task_run_config(task: Path) -> TaskRunConfig:
    """Read production execution policy flags from tests/cua/cua_stage.sh when present."""
    resolved_task = task.resolve()
    stage = resolved_task / "tests/cua/cua_stage.sh"
    if not stage.is_file():
        return TaskRunConfig()
    raw_text = stage.read_text(encoding="utf-8", errors="replace")
    stage_container_dir = (
        "/" + (Path("task") / stage.parent.relative_to(resolved_task)).as_posix()
    )
    vars_map = _parse_stage_shell_vars(raw_text, stage_container_dir)

    tokens: list[str] | None = None
    for line in _iter_stage_commands(raw_text):
        try:
            tokens = _cua_verify_run_tokens(line)
        except ValueError as exc:
            return TaskRunConfig(
                has_stage_script=True,
                policy_error=(
                    f"Cannot parse production cua-verify run flags in tests/cua/cua_stage.sh: {exc}"
                ),
            )
        if tokens is not None:
            break
    if tokens is None:
        return TaskRunConfig()
    for idx, tok in enumerate(tokens):
        if tok in (";", "&&", "||", "|", "&", ">", ">>") or re.fullmatch(
            r"\d*>>?&?\d*", tok
        ):
            tokens = tokens[:idx]
            break

    def _flag_vals(*names: str) -> list[str]:
        found: list[str] = []
        for i, tok in enumerate(tokens):
            if tok in names and i + 1 < len(tokens):
                found.append(_expand_shell_vars(tokens[i + 1], vars_map))
            else:
                for name in names:
                    if tok.startswith(name + "="):
                        found.append(_expand_shell_vars(tok.split("=", 1)[1], vars_map))
                        break
        return found

    def _flag_val(*names: str) -> str | None:
        vals = _flag_vals(*names)
        return vals[-1] if vals else None

    def _int(names: str | tuple[str, ...], default: int, *, minimum: int = 0) -> int:
        keys = (names,) if isinstance(names, str) else names
        raw = _flag_val(*keys)
        if raw is None or "$" in raw:
            return default
        try:
            return max(minimum, int(raw))
        except ValueError:
            return default

    def _float(
        names: str | tuple[str, ...], default: float, *, minimum: float = 0.0
    ) -> float:
        keys = (names,) if isinstance(names, str) else names
        raw = _flag_val(*keys)
        if raw is None or "$" in raw:
            return default
        try:
            return max(minimum, float(raw))
        except ValueError:
            return default

    defaults = Policy()
    default_retry = defaults.retry
    unmeasured_raw = _flag_val("--unmeasured")
    unmeasured = (
        unmeasured_raw if unmeasured_raw in ("fail", "exclude") else defaults.unmeasured
    )
    on_turn_raw = _flag_val("--on-turn-limit")
    on_turn = (
        on_turn_raw if on_turn_raw in ("judge", "error") else defaults.on_turn_limit
    )
    reset_raw = _flag_val("--reset-cmd")
    reset_cmd = reset_raw.strip() if reset_raw and "$" not in reset_raw else None
    has_bash_user_flag = any(
        tok == "--bash-user" or tok.startswith("--bash-user=") for tok in tokens
    )
    bash_user_raw = _flag_val("--bash-user")
    policy_error: str | None = None
    if has_bash_user_flag:
        cleaned_user = (bash_user_raw or "").strip()
        if not cleaned_user or cleaned_user.startswith("-") or "$" in cleaned_user:
            bash_user = None
            policy_error = (
                f"Invalid or unresolved production --bash-user {bash_user_raw!r} in tests/cua/cua_stage.sh "
                "(calibration cannot match production bash confinement)"
            )
        else:
            bash_user = cleaned_user
    else:
        bash_user = None
    block_patterns = tuple(p for p in _flag_vals("--block-pattern") if p)
    judge_output_patterns = tuple(p for p in _flag_vals("--judge-bash-output") if p)

    retry = RetryPolicy(
        infra_retries=_int("--infra-retries", default_retry.infra_retries, minimum=0),
        rate_limit_backoff_s=_float(
            "--rate-limit-backoff-s", default_retry.rate_limit_backoff_s, minimum=0.0
        ),
        transient_backoff_s=_float(
            "--transient-backoff-s", default_retry.transient_backoff_s, minimum=0.0
        ),
    )
    policy = Policy(
        samples=_int("--samples", defaults.samples, minimum=1),
        judge_samples=_int("--judge-samples", defaults.judge_samples, minimum=1),
        judge_concurrency=_int(
            "--judge-concurrency", defaults.judge_concurrency, minimum=1
        ),
        timeout_s=_float("--timeout-s", defaults.timeout_s, minimum=60.0),
        on_turn_limit=on_turn,
        retry=retry,
        evidence_reruns=_int("--evidence-reruns", defaults.evidence_reruns, minimum=0),
        defect_reruns=_int("--defect-reruns", defaults.defect_reruns, minimum=0),
        unmeasured=unmeasured,
        max_unmeasured_weight=_float(
            "--max-unmeasured-weight", defaults.max_unmeasured_weight, minimum=0.0
        ),
    )
    return TaskRunConfig(
        policy=policy,
        judge_output_max_chars=_int(
            "--judge-bash-output-chars", BashPolicy.judge_output_max_chars, minimum=1
        ),
        max_judge_shots=_int("--max-judge-shots", 16, minimum=1),
        include_explorer_report="--include-explorer-report" in tokens,
        reset_cmd=reset_cmd,
        has_stage_script=True,
        enable_bash="--enable-bash" in tokens,
        bash_user=bash_user,
        block_patterns=block_patterns,
        judge_output_patterns=judge_output_patterns,
        policy_error=policy_error,
    )


class _ContainerTarget(AppTarget):
    """Desktop AppTarget whose reset() runs inside the isolated QA container."""

    def __init__(
        self,
        execute: DesktopExec,
        reset_cmd: str | None = None,
        variant_setup: str | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self._execute = execute
        self._container_reset_cmd = reset_cmd
        self._variant_setup = (variant_setup or "").strip()
        self._resets = 0

    async def reset(self) -> None:
        self._resets += 1
        if self._resets == 1 or not self._container_reset_cmd:
            return
        cmd = self._container_reset_cmd
        rc, out = await self._execute(f"bash -lc {shlex.quote(cmd)}")
        if rc != 0:
            detail = out[-400:].decode(errors="replace").strip()
            raise TargetResetError(f"Reset command failed ({rc}): {detail or cmd}")
        if self._variant_setup:
            rc_v, out_v = await self._execute(
                "set -eo pipefail\n" + self._variant_setup
            )
            if rc_v != 0:
                detail_v = out_v[-400:].decode(errors="replace").strip()
                raise TargetResetError(
                    f"Variant re-setup after reset failed ({rc_v}): {detail_v}"
                )


async def _resolve_container_bash_user(
    execute: DesktopExec, bash_user: str
) -> tuple[str, str, str, str]:
    """Resolve ``(uid, gid, home, username)`` inside the container and require ``setpriv``."""
    quoted = shlex.quote(bash_user)
    probe_cmd = (
        f"command -v setpriv >/dev/null 2>&1 && "
        f"u=$(id -u {quoted} 2>/dev/null) && "
        f"g=$(id -g {quoted} 2>/dev/null) && "
        f"h=$(getent passwd {quoted} | cut -d: -f6) && "
        f'printf "%s\\n%s\\n%s\\n" "$u" "$g" "$h"'
    )
    rc, out = await execute(probe_cmd)
    lines = [
        ln.strip() for ln in out.decode(errors="replace").splitlines() if ln.strip()
    ]
    if rc != 0 or len(lines) < 3 or not lines[0].isdigit() or not lines[1].isdigit():
        raise ValueError(
            f"Production --bash-user {bash_user!r} is unavailable in the reference image "
            "(calibration cannot match production bash confinement)"
        )
    return lines[0], lines[1], lines[2], bash_user


def _make_container_shell_runner(
    execute: DesktopExec, bash_user_spec: tuple[str, str, str, str] | None
) -> Callable[[str, float], Awaitable[BashResult]]:
    """Build a BashPolicy runner that executes commands inside the calibration container."""

    async def shell(text: str, timeout: float) -> BashResult:
        cmd_to_run = text
        if bash_user_spec is not None:
            uid, gid, home, uname = bash_user_spec
            cmd_to_run = (
                f"{{ cd {shlex.quote(home)} 2>/dev/null || cd /; }} && "
                f"exec env -i PATH={shlex.quote(USER_PATH)} "
                f"HOME={shlex.quote(home)} USER={shlex.quote(uname)} "
                f"LOGNAME={shlex.quote(uname)} DISPLAY={shlex.quote(DISPLAY)} "
                f"setpriv --reuid={uid} --regid={gid} --clear-groups --no-new-privs "
                f"/bin/sh -c {shlex.quote(text)}"
            )
        try:
            async with asyncio.timeout(min(timeout, 60)):
                rc_sh, raw = await execute(cmd_to_run, MAX_BASH_OUTPUT_BYTES + 1)
        except TimeoutError:
            return BashResult("", "Command timed out", 124)
        return truncate_bash_output(raw, b"", rc_sh)

    return shell


async def grade_variant(
    execute: DesktopExec,
    session: SessionSpec,
    directory: Path,
    model: str,
    setup: str,
    params: dict[str, Any],
    *,
    allow: str,
    judge_output: list[str],
    run_config: TaskRunConfig | None = None,
    variant_setup: str | None = None,
) -> CuaReport:
    """Run the production Explorer and Judge against one isolated offline desktop."""
    cfg = run_config or TaskRunConfig()
    if cfg.policy_error:
        raise ValueError(cfg.policy_error)
    pattern = re.compile(allow) if allow else None
    reapply_setup = variant_setup or ""
    target = _ContainerTarget(
        execute,
        reset_cmd=cfg.reset_cmd,
        variant_setup=reapply_setup,
        kind="desktop",
        display=DISPLAY,
        width=DISPLAY_WIDTH,
        height=DISPLAY_HEIGHT,
    )
    await execute(DISPLAY_START)
    rc, output = await execute("set -eo pipefail\n" + setup)
    if rc:
        raise ValueError(
            f"Challenge setup failed ({rc}): {output[-400:].decode(errors='replace')}"
        )
    if reapply_setup.strip():
        rc_v, output_v = await execute("set -eo pipefail\n" + reapply_setup)
        if rc_v:
            raise ValueError(
                f"Challenge variant failed ({rc_v}): {output_v[-400:].decode(errors='replace')}"
            )

    async def command(
        args: list[str], env: dict[str, str], timeout: float
    ) -> tuple[int, bytes, bytes]:
        if args[0] in ("import", "scrot"):
            rc_cap, png = await execute(CAPTURE, 8_000_000)
            if not rc_cap and is_valid_png(png):
                Path(args[-1]).write_bytes(png)
                return 0, b"", b""
            return 1, b"", b"Desktop capture failed"
        async with asyncio.timeout(timeout):
            return (*await execute(shlex.join(args)), b"")

    bash_enabled = cfg.enable_bash if cfg.has_stage_script else bool(allow)
    bash_user_spec = (
        await _resolve_container_bash_user(execute, cfg.bash_user)
        if bash_enabled and cfg.bash_user
        else None
    )
    shell = _make_container_shell_runner(execute, bash_user_spec)

    effective_judge_output = (
        list(cfg.judge_output_patterns) if cfg.has_stage_script else list(judge_output)
    )
    policy = BashPolicy(
        enabled=bash_enabled,
        runner=shell,
        blocked_patterns=parse_blocked_patterns(cfg.block_patterns),
        judge_output_patterns=effective_judge_output,
        judge_output_max_chars=cfg.judge_output_max_chars,
        validator=(
            (
                lambda cmd, cwd: (
                    None
                    if pattern.fullmatch(cmd.strip())
                    else "Use one allowed command at a time."
                )
            )
            if pattern is not None
            else None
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
        judge=MultimodalJudge(
            model,
            max_shots=cfg.max_judge_shots,
            include_explorer_report=cfg.include_explorer_report,
        ),
        policy=cfg.policy,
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
    variant_script: str,
    params: dict[str, Any],
    model: str,
    explorer_sha: str,
    judge_sha: str,
    run_config: TaskRunConfig | None = None,
) -> Path:
    """Cache each unique (session, variant) execution by image, model, shared inputs, policy and setup."""
    cfg = run_config or TaskRunConfig()
    identity = {
        "calibration_version": 3,
        "image": digest,
        "model": model,
        "shared_exec_sha": shared_exec_sha,
        "session_sha": Rubric(sessions=[session]).sha256,
        "setup": plan.setup,
        "allow": plan.allow,
        "judge_output": plan.judge_output,
        "gcovr_summary": plan.gcovr_summary,
        "variant": variant_script,
        "params": params,
        "explorer_sha": explorer_sha,
        "judge_sha": judge_sha,
        "run_config": cfg.cache_dict(),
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
    path_locks: dict[Path, asyncio.Lock] | None = None,
    refreshed_paths: set[Path] | None = None,
    fresh: bool = False,
    run_config: TaskRunConfig | None = None,
) -> list[Observation]:
    """Run unique (session, variant) setups through Explorer + Judge and extract per-case grades."""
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

    effective_cfg = run_config or TaskRunConfig()
    explorer_sha = PydanticAiExplorer(model).system_prompt_sha256
    judge_sha = MultimodalJudge(model).system_prompt_sha256
    sem = semaphore or asyncio.Semaphore(max(1, concurrency))
    locks = path_locks if path_locks is not None else {}
    refreshed = refreshed_paths if refreshed_paths is not None else set()

    groups: dict[tuple[str, str], list[tuple[int, Variant]]] = {}
    for pos, case in enumerate(plan.cases):
        session = owners[case.criterion_id]
        groups.setdefault((session.id, case.variant), []).append((pos, case))
    ordered_groups = list(groups.values())

    async def run_group(
        group_index: int, entries: list[tuple[int, Variant]]
    ) -> list[tuple[int, Observation]]:
        first_case = entries[0][1]
        session = owners[first_case.criterion_id]
        variant_script = first_case.variant
        path = _variant_cache_dir(
            root,
            digest,
            shared_exec_sha,
            session,
            plan,
            variant_script,
            params,
            model,
            explorer_sha,
            judge_sha,
            run_config=effective_cfg,
        )
        saved = path / "reward-details.json"
        profile = path / "gcovr.json"
        lock = locks.setdefault(path, asyncio.Lock())

        def _default_rows(
            reason: str = "Waiting for calibration budget",
        ) -> list[Observation]:
            return [
                Observation(
                    **case.model_dump(include=set(Label.model_fields)),
                    kind="run",
                    status="error",
                    reason=reason,
                    variant=case.variant,
                )
                for _, case in entries
            ]

        def _extract_rows(
            report: CuaReport, raw_gcovr: bytes | None
        ) -> list[Observation]:
            extracted: list[Observation] = []
            for idx, (_, case) in enumerate(entries):
                src: list[SourceMeasure] = []
                cov_err: str | None = None
                if plan.gcovr_summary:
                    if raw_gcovr is not None:
                        try:
                            src = (
                                source_counts(raw_gcovr, source=case.case_id)
                                if idx == 0
                                else []
                            )
                        except ValueError:
                            cov_err = "Missing or invalid gcovr summary"
                    else:
                        cov_err = "Missing or invalid gcovr summary"
                extracted.append(
                    observed_grade(
                        case,
                        report,
                        variant=case.variant,
                        report_path=str(saved.relative_to(root)),
                        source=src,
                        coverage_error=cov_err,
                    )
                )
            return extracted

        async with lock:
            already_fresh = path in refreshed
            if fresh and not already_fresh:
                saved.unlink(missing_ok=True)
                profile.unlink(missing_ok=True)
            use_cache = (not fresh) or already_fresh
            raw_gcovr: bytes | None = None
            if use_cache and plan.gcovr_summary and profile.is_file():
                try:
                    candidate_cov = profile.read_bytes()
                    source_counts(candidate_cov, source=first_case.case_id)
                    raw_gcovr = candidate_cov
                except (OSError, ValueError):
                    raw_gcovr = None

            rows = _default_rows()
            if use_cache and saved.exists():
                try:
                    report = CuaReport.model_validate_json(saved.read_bytes())
                    if (
                        report.provenance.get("rubric_sha256")
                        == Rubric(sessions=[session]).sha256
                    ):
                        rows = _extract_rows(report, raw_gcovr)
                except (OSError, ValueError):
                    pass

            needs_run = any(r.status == "error" for r in rows) or (
                bool(plan.gcovr_summary) and raw_gcovr is None
            )
            if needs_run and (deadline - time.monotonic() > 15):
                async with sem:
                    remaining = deadline - time.monotonic()
                    if remaining <= 15:
                        return [(pos, row) for (pos, _), row in zip(entries, rows)]
                    cids_label = (
                        first_case.criterion_id
                        if len(entries) == 1
                        else f"{session.id} ({len(entries)} criteria)"
                    )
                    print(
                        f"Calibration · {group_index}/{len(ordered_groups)} · {cids_label} ({first_case.case_id})",
                        file=sys.stderr,
                    )
                    try:
                        rows = _default_rows("Calibration retry did not complete.")
                        stage_dir = (
                            path.with_name(f"{path.name}-retry-{time.time_ns()}")
                            if path.exists()
                            else path
                        )
                        stage_dir.mkdir(parents=True, exist_ok=True)
                        (stage_dir / "case.json").write_text(
                            first_case.model_dump_json(indent=2), encoding="utf-8"
                        )
                        if len(entries) > 1:
                            (stage_dir / "cases.json").write_text(
                                json.dumps(
                                    [c.model_dump() for _, c in entries], indent=2
                                ),
                                encoding="utf-8",
                            )
                        variant_cfg = replace(
                            effective_cfg,
                            policy=replace(
                                effective_cfg.policy,
                                timeout_s=min(
                                    effective_cfg.policy.timeout_s,
                                    max(60.0, remaining),
                                ),
                            ),
                        )
                        async with asyncio.timeout(remaining):
                            async with desktop(archive_path, digest) as execute:
                                report = await grade_variant(
                                    execute,
                                    session,
                                    stage_dir,
                                    model,
                                    plan.setup,
                                    params,
                                    allow=plan.allow,
                                    judge_output=plan.judge_output,
                                    run_config=variant_cfg,
                                    variant_setup=variant_script,
                                )
                                raw_gcovr = None
                                if plan.gcovr_summary:
                                    rc_cov, raw_cov = await execute(
                                        plan.gcovr_summary, 16_000_000
                                    )
                                    if not rc_cov:
                                        try:
                                            source_counts(
                                                raw_cov, source=first_case.case_id
                                            )
                                        except ValueError:
                                            raw_gcovr = None
                                        else:
                                            (stage_dir / "gcovr.json").write_bytes(
                                                raw_cov
                                            )
                                            raw_gcovr = raw_cov
                                if stage_dir != path:
                                    if path.exists():
                                        path.rename(
                                            path.with_name(
                                                f"{path.name}-attempt-{time.time_ns()}"
                                            )
                                        )
                                    stage_dir.rename(path)
                                refreshed.add(path)
                                rows = _extract_rows(report, raw_gcovr)
                    except TimeoutError:
                        for row in rows:
                            if row.status == "error":
                                row.reason = "Calibration variant timed out. Rerun with more time."
                    except (
                        CuaInfraError,
                        TargetResetError,
                        ValueError,
                        OSError,
                        subprocess.SubprocessError,
                    ) as exc:
                        for row in rows:
                            if row.status == "error":
                                row.reason = (
                                    f"Blocked ({type(exc).__name__}): {str(exc)[:250]}"
                                )
            return [(pos, row) for (pos, _), row in zip(entries, rows)]

    results_by_pos: dict[int, Observation] = {}
    for group_results in await asyncio.gather(
        *(run_group(i, entries) for i, entries in enumerate(ordered_groups, 1))
    ):
        for pos, row in group_results:
            results_by_pos[pos] = row
    return [results_by_pos[i] for i in range(len(plan.cases))]
