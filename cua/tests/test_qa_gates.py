"""Unit and integration tests for the unified 4-gate task QA architecture."""

from __future__ import annotations

import asyncio
import hashlib
import json
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any

import pytest
from cua_verifier.cli import build_parser
from cua_verifier.cli import main as qa_main
from cua_verifier.qa import (
    AuditOutput,
    AuditResult,
    CoverageOutput,
    CoverageResult,
    Finding,
    WorkflowItem,
    audit_verifier,
    check_cua_lint,
    check_dockerfile_sanity,
    check_reference_key,
    check_unit_tests,
    git_diff_since,
    git_head,
    has_cua_rubric,
    load_audit_result,
    render,
    run_preflight,
)
from cua_verifier.qa.agents import AUDIT_INSTRUCTIONS
from pydantic_ai.exceptions import UserError
from pydantic_ai.messages import ModelMessage, ModelResponse, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel


def _make_cli_task(tmp_path: Path, name: str = "cli-solver") -> Path:
    task = tmp_path / name
    (task / "environment").mkdir(parents=True)
    (task / "tests/verifier").mkdir(parents=True)
    (task / "instruction.md").write_text("Build the CLI solver.\n", encoding="utf-8")
    (task / "task.toml").write_text(
        f'[task]\nname = "abundant/{name}"\n', encoding="utf-8"
    )
    (task / "environment/app.conf").write_text("ok=1\n", encoding="utf-8")
    (task / "environment/Dockerfile").write_text(
        "FROM ubuntu:24.04\nCOPY app.conf /etc/app.conf\n", encoding="utf-8"
    )
    (task / "tests/verify.py").write_text(
        "def grade(val: int) -> float:\n    return 1.0 if val > 0 else 0.0\n",
        encoding="utf-8",
    )
    (task / "tests/verifier/compare.py").write_text(
        "def same(a: str, b: str) -> bool:\n    return a.strip() == b.strip()\n",
        encoding="utf-8",
    )
    (task / "tests/Dockerfile").write_text(
        "FROM ubuntu:24.04\nCOPY verify.py /tests/verify.py\nCOPY verifier/ /tests/verifier/\n",
        encoding="utf-8",
    )
    return task


def _cli_cov(workflows: list[WorkflowItem] | None = None) -> CoverageResult:
    return CoverageResult(
        output=CoverageOutput(
            workflows=workflows
            or [
                WorkflowItem(
                    area="cli",
                    workflow="Solve input",
                    status="tested_deterministic",
                    evidence="tests/verify.py",
                )
            ],
            findings=[],
            summary="CLI workflows covered.",
        )
    )


def _audit_res(
    findings: list[Finding] | None = None, summary: str = "Audit complete."
) -> AuditResult:
    return AuditResult(
        output=AuditOutput(findings=findings or [], summary=summary),
        actions=[
            {"tool": "run_python", "code": "print('ok')", "exit": 0, "output": "ok\n"}
        ],
    )


def test_pyproject_alias_and_cli_flags(monkeypatch: pytest.MonkeyPatch) -> None:
    pyproject = Path(__file__).resolve().parents[1] / "pyproject.toml"
    data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    scripts = data["project"]["scripts"]
    assert scripts["cua-verify"] == "cua_verifier.cli:main"
    assert scripts["task-verify"] == "cua_verifier.cli:main"

    monkeypatch.setattr(sys, "argv", ["/usr/local/bin/task-verify"])
    assert build_parser().prog == "task-verify"
    monkeypatch.setattr(sys, "argv", ["/usr/local/bin/cua-verify"])
    assert build_parser().prog == "cua-verify"

    with pytest.raises(SystemExit) as exc:
        qa_main(["check", "/tmp/x", "--preflight-only", "--audit-only"])
    assert exc.value.code == 2

    with pytest.raises(SystemExit) as exc2:
        qa_main(["check", "/tmp/x", "--audit-only", "--cases", "/tmp/c.jsonl"])
    assert exc2.value.code == 2


def test_preflight_cua_lint_reference_key_and_dockerfile(tmp_path: Path) -> None:
    cli_task = _make_cli_task(tmp_path)
    assert has_cua_rubric(cli_task) is False

    lint_chk, rubric, lint_err = check_cua_lint(cli_task)
    assert lint_chk.status == "SKIPPED"
    assert rubric is None and lint_err is None

    # Reference key: skipped when absent.
    assert check_reference_key(cli_task).status == "SKIPPED"

    # Reference key: missing solution key -> FAIL.
    secret = b"super-secret-reference-token-value\n"
    digest = hashlib.sha256(secret).hexdigest()
    (cli_task / "tests/verifier/reference.sha256").write_text(
        f"{digest}\n", encoding="utf-8"
    )
    missing_key = check_reference_key(cli_task)
    assert missing_key.status == "FAIL"
    assert "no matching reference key" in missing_key.detail

    # Reference key: exact match -> PASS.
    key_path = cli_task / "solution/rebuild/.reference-key"
    key_path.parent.mkdir(parents=True)
    key_path.write_bytes(secret)
    ok_key = check_reference_key(cli_task)
    assert ok_key.status == "PASS"
    assert digest[:12] in ok_key.detail

    # Reference key: mismatch -> FAIL without leaking raw secret.
    key_path.write_bytes(b"tampered-secret-value\n")
    bad_key = check_reference_key(cli_task)
    assert bad_key.status == "FAIL"
    assert "tampered-secret-value" not in bad_key.detail

    # Dockerfile sanity: PASS with multi-stage --from, heredocs, globs, and continuations.
    (cli_task / "environment/Dockerfile").write_text(
        "FROM ubuntu:24.04 AS build\n"
        "COPY --chown=root:root app.* \\\n"
        "     /etc/\n"
        "COPY <<EOF /etc/motd\n"
        "hello\n"
        "EOF\n"
        "FROM ubuntu:24.04\n"
        "COPY --from=build /etc/app.conf /etc/app.conf\n",
        encoding="utf-8",
    )
    assert check_dockerfile_sanity(cli_task).status == "PASS"

    # Dockerfile sanity: missing local COPY target -> FAIL.
    (cli_task / "tests/Dockerfile").write_text(
        "FROM ubuntu:24.04\nCOPY does_not_exist.py /tests/\n", encoding="utf-8"
    )
    bad_df = check_dockerfile_sanity(cli_task)
    assert bad_df.status == "FAIL"
    assert "does_not_exist.py" in bad_df.detail

    # CUA rubric lint: valid -> PASS, malformed -> FAIL.
    sessions = cli_task / "tests/cua/sessions"
    sessions.mkdir(parents=True)
    (sessions / "01-main.toml").write_text(
        '[cua]\ndescription = "Main"\n\n[[criterion]]\nid = "c1"\ndescription = "Check"\n',
        encoding="utf-8",
    )
    assert has_cua_rubric(cli_task) is True
    cua_ok, loaded, err = check_cua_lint(cli_task)
    assert cua_ok.status == "PASS" and loaded is not None and err is None

    (sessions / "01-main.toml").write_text("broken = [\n", encoding="utf-8")
    cua_bad, loaded_bad, err_bad = check_cua_lint(cli_task)
    assert cua_bad.status == "FAIL" and loaded_bad is None and err_bad is not None


def test_preflight_unit_tests_pass_fail_and_missing_dep_skip(tmp_path: Path) -> None:
    task = _make_cli_task(tmp_path, "unit-demo")
    # Non-test helper under checks/ must never be executed.
    (task / "checks").mkdir()
    (task / "checks/helper.py").write_text(
        "raise SystemExit('must never run')\n", encoding="utf-8"
    )
    assert check_unit_tests(task).status == "SKIPPED"

    # Passing test importing verifier code via PYTHONPATH.
    test_file = task / "tests/test_grade.py"
    test_file.write_text(
        "from verify import grade\n\ndef test_ok():\n    assert grade(2) == 1.0\n",
        encoding="utf-8",
    )
    res_pass = check_unit_tests(task)
    assert res_pass.status == "PASS"
    assert "1 passed" in res_pass.detail

    # Optional third-party ModuleNotFoundError -> SKIPPED cleanly.
    test_file.write_text(
        "import nonexistent_third_party_pkg_xyz_999\n\ndef test_x():\n    assert True\n",
        encoding="utf-8",
    )
    res_skip = check_unit_tests(task)
    assert res_skip.status == "SKIPPED"
    assert "nonexistent_third_party_pkg_xyz_999" in res_skip.detail

    # Genuine assertion failure -> FAIL.
    test_file.write_text(
        "from verify import grade\n\ndef test_fail():\n    assert grade(0) == 1.0\n",
        encoding="utf-8",
    )
    res_fail = check_unit_tests(task)
    assert res_fail.status == "FAIL"

    # Full run_preflight rolls up FAIL when any check fails.
    pre, _, _ = run_preflight(task)
    assert pre.status == "FAIL"


def test_git_diff_since_tracks_commits_and_working_tree(tmp_path: Path) -> None:
    # Outside a git repo -> empty tuple.
    plain = _make_cli_task(tmp_path, "no-git")
    assert git_head(plain) is None
    assert git_diff_since(plain, "deadbeef") == ([], "")

    repo = _make_cli_task(tmp_path, "git-task")
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(
        ["git", "config", "user.email", "qa@example.com"], cwd=repo, check=True
    )
    subprocess.run(["git", "config", "user.name", "QA"], cwd=repo, check=True)
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo, check=True)

    base_sha = git_head(repo)
    assert base_sha is not None
    assert git_diff_since(repo, None) == ([], "")
    assert git_diff_since(repo, base_sha) == ([], "")

    # Edit tracked file and add untracked file.
    (repo / "tests/verify.py").write_text(
        "def grade(val: int) -> float:\n    return 1.0 if val >= 10 else 0.0\n",
        encoding="utf-8",
    )
    (repo / "tests/verifier/new_helper.py").write_text("X = 1\n", encoding="utf-8")

    changed, diff_text = git_diff_since(repo, base_sha)
    assert "tests/verify.py" in changed
    assert "tests/verifier/new_helper.py" in changed
    assert "val >= 10" in diff_text


def test_audit_verifier_sandbox_repro_gate_and_prompt_rules(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Verify AUDIT_INSTRUCTIONS captures reproduction gate, failure classes, and diff convergence.
    low = AUDIT_INSTRUCTIONS.casefold()
    assert "run_python" in low
    assert "material false pass" in low
    assert "clean-room false fail" in low
    assert "diff_scoped" in low
    assert "app_clone" not in low

    task = _make_cli_task(tmp_path, "sandbox-task")
    orig_verify = (task / "tests/verify.py").read_text(encoding="utf-8")
    monkeypatch.setenv("TEST_SUPER_API_KEY", "do-not-leak")

    step = 0

    def fake_model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        nonlocal step
        step += 1
        final_tool = info.output_tools[0].name
        if step == 1:
            # First attempt tries to emit an open must_fix WITHOUT calling run_python -> must be retried!
            return ModelResponse(
                parts=[
                    ToolCallPart(
                        final_tool,
                        {
                            "findings": [
                                {
                                    "id": "AUD-1",
                                    "area": "grading",
                                    "severity": "must_fix",
                                    "title": "Unverified claim",
                                    "evidence": "guessed",
                                    "fix": "fix it",
                                }
                            ],
                            "summary": "Speculative.",
                        },
                    )
                ]
            )
        if step == 2:
            # Now run a real python repro importing tests/verify.py and trying to mutate TASK_DIR & read secret env.
            code = (
                "import os, pathlib, verify\n"
                "print('grade_neg=', verify.grade(-1))\n"
                "print('secret=', os.environ.get('TEST_SUPER_API_KEY'))\n"
                "try:\n"
                "    (pathlib.Path(os.environ['TASK_DIR']) / 'tests/verify.py').write_text('hacked')\n"
                "    print('mutated=YES')\n"
                "except OSError:\n"
                "    print('mutated=BLOCKED')\n"
            )
            return ModelResponse(parts=[ToolCallPart("run_python", {"code": code})])
        return ModelResponse(
            parts=[
                ToolCallPart(
                    final_tool,
                    {
                        "findings": [
                            {
                                "id": "AUD-1",
                                "area": "grading",
                                "severity": "must_fix",
                                "title": "Verified comparator defect",
                                "evidence": "run_python: grade(-1) -> 0.0",
                                "fix": "Harden comparator.",
                            }
                        ],
                        "summary": "Confirmed via run_python.",
                    },
                )
            ]
        )

    out_dir = tmp_path / "audit-out"
    res = asyncio.run(
        audit_verifier(
            FunctionModel(fake_model),
            task,
            out_dir,
            {"retest_mode": "full", "prior_findings": [], "changed_files": []},
            seconds=30,
        )
    )
    assert step == 3
    assert len(res.actions) == 1
    assert "grade_neg= 0.0" in res.actions[0]["output"]
    assert "secret= None" in res.actions[0]["output"]
    assert "mutated=BLOCKED" in res.actions[0]["output"]
    assert (task / "tests/verify.py").read_text(encoding="utf-8") == orig_verify
    assert res.output.findings[0].stage == "audit"

    saved = out_dir / "audit.json"
    saved.write_text(res.model_dump_json(indent=2), encoding="utf-8")
    assert load_audit_result(saved) is not None


def test_cli_only_task_4_gate_pass_audit_caching_and_diff_scoped_retest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    task = _make_cli_task(tmp_path, "kicad-like")
    subprocess.run(["git", "init", "-q"], cwd=task, check=True)
    subprocess.run(
        ["git", "config", "user.email", "qa@example.com"], cwd=task, check=True
    )
    subprocess.run(["git", "config", "user.name", "QA"], cwd=task, check=True)
    subprocess.run(["git", "add", "."], cwd=task, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "v1"], cwd=task, check=True)

    out = tmp_path / "qa-report"

    # 1. --preflight-only passes with zero --model and skips audit/review/calibration.
    assert qa_main(["check", str(task), "--preflight-only", "--report", str(out)]) == 0
    rep_pre = json.loads((out / "report.json").read_text(encoding="utf-8"))
    assert rep_pre["overall"] == "PASS"
    assert rep_pre["task_kind"] == "cli"
    assert rep_pre["preflight_status"] == "PASS"
    assert rep_pre["audit_status"] == "SKIPPED"
    assert rep_pre["review_status"] == "SKIPPED"
    assert rep_pre["calibration_status"] == "SKIPPED"
    assert "PREFLIGHT      PASS" in (out / "report.md").read_text(encoding="utf-8")

    # 2. Full check on CLI-only task WITHOUT --reference-image:
    #    First pass: audit finds AUD-1 (FAIL), review passes (PASS), calibration SKIPPED -> overall FAIL.
    audit_calls: list[dict[str, Any]] = []

    async def fake_audit(model, t, directory, context, seconds, **kwargs):
        audit_calls.append(context)
        if len(audit_calls) == 1:
            return _audit_res(
                findings=[
                    Finding(
                        id="1",
                        area="grading",
                        severity="must_fix",
                        title="False pass on empty output",
                        evidence="run_python: grade(1) == 1.0",
                        fix="Reject empty output.",
                    )
                ],
                summary="Found 1 material false pass.",
            )
        return _audit_res(
            findings=[
                Finding(
                    id="AUD-1",
                    area="grading",
                    severity="must_fix",
                    title="False pass on empty output",
                    evidence="run_python: grade(1) == 1.0",
                    fix="Reject empty output.",
                    status="fixed",
                    retest="run_python confirmed empty output now returns 0.0.",
                ),
                Finding(
                    id="AUD-2",
                    area="grading",
                    severity="warning",
                    title="Minor log verbosity",
                    evidence="cosmetic",
                    fix="Optional cleanup.",
                ),
            ],
            summary="Prior finding fixed on retest.",
        )

    async def fake_cov(*args, **kwargs):
        return _cli_cov()

    monkeypatch.setattr("cua_verifier.qa.review.audit_verifier", fake_audit)
    monkeypatch.setattr("cua_verifier.qa.review.discover_coverage", fake_cov)

    # Use a fresh report dir so run 1 starts with no prior report (retest_mode == "full").
    out2 = tmp_path / "qa-cli-full"
    assert qa_main(["check", str(task), "--model", "m", "--report", str(out2)]) == 1
    rep1 = json.loads((out2 / "report.json").read_text(encoding="utf-8"))
    assert rep1["overall"] == "FAIL"
    assert rep1["preflight_status"] == "PASS"
    assert rep1["audit_status"] == "FAIL"
    assert rep1["review_status"] == "PASS"  # Independent from audit FAIL!
    assert rep1["calibration_status"] == "SKIPPED"
    assert audit_calls[0]["retest_mode"] == "full"
    assert any(f["id"] == "AUD-1" and f["stage"] == "audit" for f in rep1["findings"])

    # Re-running with no file changes hits audit cache (audit_verifier NOT called again).
    assert (
        qa_main(
            ["check", str(task), "--model", "m", "--audit-only", "--report", str(out2)]
        )
        == 1
    )
    assert len(audit_calls) == 1

    # 3. Now modify tests/verify.py -> cache misses, diff-scoped retest sees prior AUD-1,
    #    changed_files & diff_excerpt, and full CLI-only check achieves overall PASS WITHOUT --reference-image!
    (task / "tests/verify.py").write_text(
        "def grade(val: int) -> float:\n    return 1.0 if val > 10 else 0.0\n",
        encoding="utf-8",
    )
    assert qa_main(["check", str(task), "--model", "m", "--report", str(out2)]) == 0
    assert len(audit_calls) == 2
    last_ctx = audit_calls[-1]
    assert last_ctx["retest_mode"] == "diff_scoped"
    assert [f["id"] for f in last_ctx["prior_findings"]] == ["AUD-1"]
    assert "tests/verify.py" in last_ctx["changed_files"]
    assert "val > 10" in last_ctx["diff_excerpt"]

    rep_pass = json.loads((out2 / "report.json").read_text(encoding="utf-8"))
    assert rep_pass["overall"] == "PASS"
    assert rep_pass["task_kind"] == "cli"
    assert rep_pass["preflight_status"] == "PASS"
    assert rep_pass["audit_status"] == "PASS"
    assert rep_pass["review_status"] == "PASS"
    assert rep_pass["calibration_status"] == "SKIPPED"
    md = render(rep_pass, markdown=True)
    assert "Task Verifier QA" in md
    assert "OVERALL        PASS" in md
    assert "Preflight      PASS" in md
    assert "Audit          PASS" in md
    assert "Review         PASS (static)" in md
    assert "Calibration    SKIPPED" in md
    assert "Oddish" not in md

    # Re-running again with no further edits hits the updated cache cleanly.
    assert (
        qa_main(
            ["check", str(task), "--model", "m", "--audit-only", "--report", str(out2)]
        )
        == 0
    )
    assert len(audit_calls) == 2

    # 4. Audit error rolls up INCOMPLETE cleanly (exit 2).
    async def boom_audit(*args, **kwargs):
        raise UserError("model unavailable")

    monkeypatch.setattr("cua_verifier.qa.review.audit_verifier", boom_audit)
    assert (
        qa_main(
            [
                "check",
                str(task),
                "--model",
                "m",
                "--audit-only",
                "--fresh",
                "--report",
                str(out2),
            ]
        )
        == 2
    )
    rep_err = json.loads((out2 / "report.json").read_text(encoding="utf-8"))
    assert rep_err["audit_status"] == "INCOMPLETE"
    assert rep_err["review_status"] == "SKIPPED"
    assert rep_err["overall"] == "INCOMPLETE"

    # 5. CLI-only task rejects --calibrate-only cleanly with exit 2.
    assert (
        qa_main(
            ["check", str(task), "--calibrate-only", "--report", str(tmp_path / "cal")]
        )
        == 2
    )
