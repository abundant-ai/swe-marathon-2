"""Unit and integration tests for task verifier QA (preflight, audit, review, calibration)."""

from __future__ import annotations

import asyncio
import hashlib
import json
import subprocess
import sys
import tomllib
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest
from cua_verifier.cli import build_parser
from cua_verifier.cli import main as qa_main
from cua_verifier.qa import challenge as ch_mod
from cua_verifier.qa import review as rev_mod
from cua_verifier.qa.agents import (
    _make_static_tools,
    audit_verifier,
    load_audit_result,
    validate_audit_proofs,
)
from cua_verifier.qa.challenge import TaskRunConfig, grade_variant, task_run_config
from cua_verifier.qa.desktop import (
    python_sandbox,
    resolve_python_image,
    run_isolated_pytest,
)
from cua_verifier.qa.models import (
    AuditOutput,
    AuditResult,
    CoverageOutput,
    CoverageResult,
    Dispute,
    Finding,
    PreflightCheck,
    PreflightResult,
    ProbeRecord,
    WorkflowItem,
)
from cua_verifier.qa.preflight import (
    check_cua_lint,
    check_dockerfile_sanity,
    check_packaging_hygiene,
    check_reference_key,
    check_unit_tests,
    has_cua_rubric,
    run_preflight,
    validate_task_dir,
)
from cua_verifier.qa.report import render
from cua_verifier.qa.review import (
    _make_report,
    apply_disputes,
    dispute_finding,
    load_disputes,
    run_qa,
    save_disputes,
)
from cua_verifier.schema import Criterion, CuaReport, SessionSpec
from cua_verifier.session import BashPolicy, run_guarded_bash
from pydantic_ai.exceptions import UserError
from pydantic_ai.messages import ModelMessage, ModelResponse, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel


def _stub_passing_preflight(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        rev_mod,
        "run_preflight",
        lambda *a, **kw: (
            PreflightResult(
                status="PASS",
                checks=[
                    PreflightCheck(name="dockerfile_sanity", status="PASS", detail="ok")
                ],
            ),
            None,
            None,
        ),
    )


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
    probe_ids = sorted({pid for f in (findings or []) for pid in f.repro_probes} or {1})
    return AuditResult(
        output=AuditOutput(findings=findings or [], summary=summary),
        actions=[
            {
                "probe_id": pid,
                "tool": "run_python",
                "code": "print('ok')",
                "exit": 0,
                "output": f"[probe #{pid}] exit=0\nok",
            }
            for pid in probe_ids
        ],
        probes=[
            ProbeRecord(
                probe_id=pid,
                code_sha256=hashlib.sha256(b"print('ok')").hexdigest(),
                rc=0,
                stdout_tail="ok\n",
                stderr_tail="",
            )
            for pid in probe_ids
        ],
    )


def test_pyproject_alias_and_cli_flags(monkeypatch: pytest.MonkeyPatch) -> None:
    pyproject = Path(__file__).resolve().parents[1] / "pyproject.toml"
    data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    scripts = data["project"]["scripts"]
    assert scripts["cua-verify"] == "cua_verifier.cli:main"
    assert scripts["task-verify"] == "cua_verifier.cli:main"
    assert any(dep.startswith("pytest") for dep in data["project"]["dependencies"])

    monkeypatch.setattr(sys, "argv", ["/usr/local/bin/task-verify"])
    assert build_parser().prog == "task-verify"
    monkeypatch.setattr(sys, "argv", ["/usr/local/bin/cua-verify"])
    assert build_parser().prog == "cua-verify"

    with pytest.raises(SystemExit) as exc:
        qa_main(["check", "/tmp/x", "--preflight-only", "--review-only"])
    assert exc.value.code == 2

    with pytest.raises(SystemExit) as exc2:
        qa_main(["check", "/tmp/x", "--review-only", "--cases", "/tmp/c.jsonl"])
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


def test_preflight_nonexistent_empty_all_skipped_and_relative_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. Nonexistent task directory fails BEFORE creating --report dir.
    missing = tmp_path / "does-not-exist"
    report_dir = tmp_path / "should-not-be-created"
    assert validate_task_dir(missing) is not None
    assert (
        qa_main(
            ["check", str(missing), "--preflight-only", "--report", str(report_dir)]
        )
        == 1
    )
    assert not report_dir.exists()

    pre_missing, _, _ = run_preflight(missing)
    assert pre_missing.status == "FAIL"
    assert pre_missing.checks[0].name == "task_path"

    with pytest.raises(ValueError, match="does not exist"):
        asyncio.run(run_qa(missing, None, report_dir, preflight_only=True))
    assert not report_dir.exists()

    # 2. Empty directory AND ordinary non-task project (only tests/) fail BEFORE creating --report dir.
    empty = tmp_path / "empty-dir"
    empty.mkdir()
    assert (
        qa_main(["check", str(empty), "--preflight-only", "--report", str(report_dir)])
        == 1
    )
    assert not report_dir.exists()
    assert run_preflight(empty)[0].status == "FAIL"

    plain_py = tmp_path / "ordinary-python-project"
    (plain_py / "tests").mkdir(parents=True)
    (plain_py / "tests/test_app.py").write_text("def test_ok(): assert True\n")
    assert validate_task_dir(plain_py) is not None
    assert (
        qa_main(
            ["check", str(plain_py), "--preflight-only", "--report", str(report_dir)]
        )
        == 1
    )
    assert not report_dir.exists()
    assert run_preflight(plain_py)[0].status == "FAIL"

    # 3. Valid minimal task where all 4 preflight checks are SKIPPED NEVER reports PASS.
    bare = tmp_path / "bare-task"
    bare.mkdir()
    (bare / "instruction.md").write_text("Minimal task.\n", encoding="utf-8")
    pre_bare, _, _ = run_preflight(bare)
    assert all(c.status == "SKIPPED" for c in pre_bare.checks)
    assert pre_bare.status == "SKIPPED"
    bare_out = tmp_path / "bare-report"
    assert (
        qa_main(["check", str(bare), "--preflight-only", "--report", str(bare_out)])
        == 2
    )
    rep_bare = json.loads((bare_out / "report.json").read_text(encoding="utf-8"))
    assert rep_bare["preflight_status"] == "SKIPPED"
    assert rep_bare["overall"] == "INCOMPLETE"

    # 4. Relative task path resolves and passes absolute task + test paths identically to absolute path.
    task = _make_cli_task(tmp_path, "rel-task")
    (task / "tests/test_rel.py").write_text(
        "def test_ok(): assert True\n", encoding="utf-8"
    )
    seen_calls: list[tuple[Path, list[Path]]] = []

    def fake_runner(
        resolved_task: Path, files: list[Path], image: str, timeout_s: int
    ) -> subprocess.CompletedProcess[str]:
        seen_calls.append((resolved_task, files))
        return subprocess.CompletedProcess(["docker"], 0, "1 passed in 0.01s\n", "")

    monkeypatch.chdir(tmp_path)
    rel_path = Path("rel-task")
    pre_rel, _, _ = run_preflight(rel_path, unit_test_runner=fake_runner)
    pre_abs, _, _ = run_preflight(task.resolve(), unit_test_runner=fake_runner)
    assert pre_rel.status == "PASS"
    assert pre_abs.status == "PASS"
    assert seen_calls[0] == seen_calls[1]
    assert seen_calls[0][0] == task.resolve()
    assert seen_calls[0][1] == [(task / "tests/test_rel.py").resolve()]


def test_preflight_unit_tests_isolated_runner_and_no_host_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    task = _make_cli_task(tmp_path, "unit-demo")
    # Non-test helper under checks/ must never be executed.
    (task / "checks").mkdir()
    (task / "checks/helper.py").write_text(
        "raise SystemExit('must never run')\n", encoding="utf-8"
    )
    assert check_unit_tests(task).status == "SKIPPED"

    test_file = task / "tests/test_grade.py"
    test_file.write_text(
        "from verify import grade\n\ndef test_ok():\n    assert grade(2) == 1.0\n",
        encoding="utf-8",
    )

    # 1. Mocked isolated runner verifies PASS, optional dep SKIPPED, and FAIL handling.
    res_pass = check_unit_tests(
        task,
        runner=lambda t, f, img, to: subprocess.CompletedProcess(
            ["docker"], 0, "1 passed in 0.02s\n", ""
        ),
    )
    assert res_pass.status == "PASS"
    assert "1 passed" in res_pass.detail

    res_skip = check_unit_tests(
        task,
        runner=lambda t, f, img, to: subprocess.CompletedProcess(
            ["docker"],
            2,
            "",
            (
                "ImportError while importing test module '/task/tests/test_grade.py'.\n"
                "ModuleNotFoundError: No module named 'nonexistent_third_party_pkg_xyz_999'\n"
            ),
        ),
    )
    assert res_skip.status == "SKIPPED"
    assert "nonexistent_third_party_pkg_xyz_999" in res_skip.detail

    # Real failures (ZeroDivisionError or bare pytest `E   assert` / `E   Failed:`) alongside a
    # missing optional dep must FAIL, not SKIP.
    for failure_out in (
        "E   ZeroDivisionError: division by zero\nE   ModuleNotFoundError: No module named 'missing_dep'\n",
        "E   assert 1 == 2\nE   ModuleNotFoundError: No module named 'missing_dep'\n2 failed in 0.02s\n",
        "E   Failed: boom\nE   ModuleNotFoundError: No module named 'missing_dep'\n2 failed in 0.02s\n",
    ):
        res_mixed = check_unit_tests(
            task,
            runner=lambda t, f, img, to, out=failure_out: subprocess.CompletedProcess(
                ["docker"], 1, out, ""
            ),
        )
        assert res_mixed.status == "FAIL"

    res_fail = check_unit_tests(
        task,
        runner=lambda t, f, img, to: subprocess.CompletedProcess(
            ["docker"],
            1,
            "FAILED tests/test_grade.py::test_fail - AssertionError: assert 0.0 == 1.0\n1 failed\n",
            "",
        ),
    )
    assert res_fail.status == "FAIL"

    pre, _, _ = run_preflight(
        task,
        unit_test_runner=lambda t, f, img, to: subprocess.CompletedProcess(
            ["docker"], 1, "AssertionError: boom\n1 failed\n", ""
        ),
    )
    assert pre.status == "FAIL"

    # 2. Verify run_isolated_pytest constructs hardened --network=none :ro Docker command without host secrets.
    captured_cmds: list[list[str]] = []

    def fake_docker_run(cmd, **kwargs):
        captured_cmds.append(cmd)
        assert "env" not in kwargs
        return subprocess.CompletedProcess(cmd, 0, "1 passed\n", "")

    monkeypatch.setattr("cua_verifier.qa.desktop.subprocess.run", fake_docker_run)
    run_isolated_pytest(task, [test_file], image="sha256:" + "a" * 64, timeout_s=60)
    assert len(captured_cmds) == 1
    cmd = captured_cmds[0]
    assert cmd[:4] == ["docker", "run", "--rm", "--pull=never"]
    assert "--network=none" in cmd
    assert "--memory=2g" in cmd
    assert "--cpus=2" in cmd
    assert f"{task.resolve()}:/task:ro" in cmd
    assert "cache_dir=/tmp/pytest_cache" in cmd
    assert "/task/tests/test_grade.py" in cmd

    # 3. If Docker is unavailable, NEVER silently fall back to executing untrusted tests on the host!
    def forbid_subprocess(*args, **kwargs):
        raise AssertionError(
            "Must NEVER invoke host subprocess when Docker is unavailable"
        )

    monkeypatch.setattr(
        "cua_verifier.qa.preflight.resolve_python_image", lambda img=None: None
    )
    monkeypatch.setattr("cua_verifier.qa.preflight.subprocess.run", forbid_subprocess)
    monkeypatch.setattr("cua_verifier.qa.desktop.subprocess.run", forbid_subprocess)
    no_docker = check_unit_tests(task)
    assert no_docker.status == "SKIPPED"
    assert "refusing to run untrusted unit tests on host" in no_docker.detail


def test_python_sandbox_docker_command_and_no_host_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    task = _make_cli_task(tmp_path, "py-sandbox-task")
    monkeypatch.setenv("SUPER_SECRET_API_KEY", "never-pass-to-container")

    # 1. Unavailable Docker runtime refuses to run untrusted audit probes on host.
    monkeypatch.setattr(
        "cua_verifier.qa.agents.resolve_python_image", lambda img=None: None
    )
    with pytest.raises(
        RuntimeError, match="refusing to run untrusted audit probes on host"
    ):
        asyncio.run(
            audit_verifier(
                FunctionModel(lambda m, i: ModelResponse(parts=[])),
                task,
                tmp_path / "no-docker-audit",
                {"prior_findings": [], "verifier_files": ["tests/verify.py"]},
                seconds=10,
            )
        )

    # 2. Verify python_sandbox starts a --network=none container with /task:ro and tmpfs /work.
    docker_sync_cmds: list[list[str]] = []
    docker_exec_cmds: list[tuple[Any, ...]] = []

    def fake_sync(cmd, **kwargs):
        docker_sync_cmds.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    class _FakeStream:
        def __init__(self, data: bytes) -> None:
            self._data = data
            self._done = False

        async def read(self, n: int = 65536) -> bytes:
            if self._done:
                return b""
            self._done = True
            return self._data

    class _FakeStdin:
        def __init__(self) -> None:
            self.written = bytearray()

        def write(self, data: bytes) -> None:
            self.written.extend(data)

        async def drain(self) -> None:
            return None

        def close(self) -> None:
            return None

    class _FakeProc:
        def __init__(self) -> None:
            self.stdin = _FakeStdin()
            self.stdout = _FakeStream(b"probe-ok\n")
            self.stderr = _FakeStream(b"")
            self.returncode = 0

        async def wait(self) -> int:
            return 0

        def kill(self) -> None:
            return None

    async def fake_exec(*args, **kwargs):
        docker_exec_cmds.append(args)
        return _FakeProc()

    monkeypatch.setattr("cua_verifier.qa.desktop.subprocess.run", fake_sync)
    monkeypatch.setattr(
        "cua_verifier.qa.desktop.asyncio.create_subprocess_exec", fake_exec
    )

    async def run_probe():
        async with python_sandbox(task, "sha256:" + "b" * 64) as exec_py:
            return await exec_py("print('hi')", probe_id=1, timeout_s=20)

    rc, stdout, stderr = asyncio.run(run_probe())
    assert rc == 0 and stdout == "probe-ok\n" and stderr == ""
    start_cmd = docker_sync_cmds[0]
    assert start_cmd[:3] == ["docker", "run", "--rm"]
    assert "--network=none" in start_cmd
    assert "--memory=2g" in start_cmd
    assert "--cpus=2" in start_cmd
    assert f"{task.resolve()}:/task:ro" in start_cmd
    assert "--init" in start_cmd
    assert "/work:rw,exec,mode=1777" in start_cmd
    assert "PYTHONPATH=/task/tests:/task" in start_cmd
    assert "TASK_DIR=/task" in start_cmd
    assert all("SUPER_SECRET_API_KEY" not in arg for arg in start_cmd)
    assert docker_sync_cmds[-1][:3] == ["docker", "rm", "-f"]
    assert docker_exec_cmds[0][:3] == ("docker", "exec", "-i")

    # 3. resolve_python_image returns None cleanly when docker is missing.
    def missing_docker(*args, **kwargs):
        raise FileNotFoundError("docker")

    monkeypatch.setattr("cua_verifier.qa.desktop.subprocess.run", missing_docker)
    assert resolve_python_image() is None


def test_audit_verifier_per_finding_probe_binding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    task = _make_cli_task(tmp_path, "sandbox-task")
    # Static file reader must preserve leading dots in dotfiles like solution/.reference-key.
    (task / "solution").mkdir(parents=True, exist_ok=True)
    (task / "solution/.reference-key").write_text("ref-token\n", encoding="utf-8")
    list_task_files, search_task_files, read_task_file = _make_static_tools(task)
    assert "1: ref-token" in read_task_file("solution/.reference-key")
    assert "1: ref-token" in read_task_file("./solution/.reference-key")
    assert "solution/.reference-key" in list_task_files("solution")
    assert "solution/.reference-key:1: ref-token" in search_task_files("ref-token")

    executed_probes: list[tuple[int, str]] = []

    @asynccontextmanager
    async def fake_sandbox(t: Path, img: str):
        assert t == task.resolve()

        async def exec_python(
            code: str, *, probe_id: int, timeout_s: int = 20
        ) -> tuple[int, str, str]:
            executed_probes.append((probe_id, code))
            return 0, f"ran probe {probe_id}\n", ""

        yield exec_python

    step = 0

    def fake_model_missing_and_bogus(
        messages: list[ModelMessage], info: AgentInfo
    ) -> ModelResponse:
        nonlocal step
        step += 1
        final_tool = info.output_tools[0].name
        if step == 1:
            # Attempt 1: open must_fix WITHOUT repro_probes -> must retry.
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
            return ModelResponse(
                parts=[ToolCallPart("run_python", {"code": "print('probe1')"})]
            )
        if step == 3:
            # Attempt 2: cite unexecuted probe ID 99 -> must retry!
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
                                    "title": "Claim citing bogus probe",
                                    "evidence": "fake",
                                    "fix": "fix it",
                                    "repro_probes": [99],
                                }
                            ],
                            "summary": "Bogus probe.",
                        },
                    )
                ]
            )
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
                                "title": "Verified defect",
                                "evidence": "[probe #1] ran probe 1",
                                "fix": "Harden comparator.",
                                "repro_probes": [1],
                            }
                        ],
                        "summary": "Confirmed via probe #1.",
                    },
                )
            ]
        )

    out_dir = tmp_path / "audit-out"
    res1 = asyncio.run(
        audit_verifier(
            FunctionModel(fake_model_missing_and_bogus),
            task,
            out_dir,
            {"prior_findings": [], "verifier_files": ["tests/verify.py"]},
            seconds=30,
            sandbox_factory=fake_sandbox,
            request_limit=20,
        )
    )
    assert step == 4
    assert res1.output.findings[0].repro_probes == [1]

    # Run 2: multiple distinct findings reusing one probe [1] must be rejected until probe #2 runs.
    executed_probes.clear()
    step2 = 0

    def fake_model_reuse(
        messages: list[ModelMessage], info: AgentInfo
    ) -> ModelResponse:
        nonlocal step2
        step2 += 1
        final_tool = info.output_tools[0].name
        if step2 == 1:
            return ModelResponse(
                parts=[ToolCallPart("run_python", {"code": "print('probe1')"})]
            )
        if step2 == 2:
            # Two distinct findings (one open must_fix, one fixed) both citing ONLY probe #1 -> rejected!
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
                                    "title": "First defect",
                                    "evidence": "probe #1",
                                    "fix": "fix 1",
                                    "repro_probes": [1],
                                },
                                {
                                    "id": "AUD-2",
                                    "area": "grading",
                                    "severity": "must_fix",
                                    "title": "Second defect piggybacking on probe #1",
                                    "evidence": "probe #1",
                                    "fix": "fix 2",
                                    "status": "fixed",
                                    "retest": "claimed fixed",
                                    "repro_probes": [1],
                                },
                            ],
                            "summary": "Piggybacked.",
                        },
                    )
                ]
            )
        if step2 == 3:
            return ModelResponse(
                parts=[ToolCallPart("run_python", {"code": "print('probe2')"})]
            )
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
                                "title": "First verified defect",
                                "evidence": "[probe #1] ran probe 1",
                                "fix": "Harden comparator 1.",
                                "repro_probes": [1],
                            },
                            {
                                "id": "AUD-2",
                                "area": "grading",
                                "severity": "must_fix",
                                "title": "Second verified defect",
                                "evidence": "[probe #2] ran probe 2",
                                "fix": "Harden comparator 2.",
                                "status": "fixed",
                                "retest": "[probe #2] confirmed fixed",
                                "repro_probes": [2],
                            },
                        ],
                        "summary": "Confirmed via distinct probes.",
                    },
                )
            ]
        )

    res = asyncio.run(
        audit_verifier(
            FunctionModel(fake_model_reuse),
            task,
            out_dir,
            {"prior_findings": [], "verifier_files": ["tests/verify.py"]},
            seconds=30,
            sandbox_factory=fake_sandbox,
            request_limit=20,
        )
    )
    assert step2 == 4
    assert [pid for pid, _ in executed_probes] == [1, 2]
    assert len(res.probes) == 2
    assert res.probes[0].probe_id == 1
    assert res.probes[0].code_sha256 == hashlib.sha256(b"print('probe1')").hexdigest()
    assert res.probes[0].stdout_tail == "ran probe 1"
    assert "[probe #1]" in res.actions[0]["output"]
    assert "[probe #2]" in res.actions[1]["output"]
    assert res.output.findings[0].repro_probes == [1]
    assert res.output.findings[1].repro_probes == [2]
    assert all(f.stage == "audit" for f in res.output.findings)

    saved = out_dir / "audit.json"
    saved.write_text(res.model_dump_json(indent=2), encoding="utf-8")
    assert load_audit_result(saved) is not None

    # Tampered audit.json citing a non-recorded probe ID must fail cache validation.
    tampered = json.loads(saved.read_text(encoding="utf-8"))
    tampered["output"]["findings"][0]["repro_probes"] = [42]
    saved.write_text(json.dumps(tampered), encoding="utf-8")
    assert load_audit_result(saved) is None

    # Cached open must_fix / fixed findings with missing or reused probes must also fail cache validation.
    missing_probe = json.loads(res.model_dump_json())
    missing_probe["output"]["findings"][0]["repro_probes"] = []
    saved.write_text(json.dumps(missing_probe), encoding="utf-8")
    assert load_audit_result(saved) is None

    reused_probe = json.loads(res.model_dump_json())
    reused_probe["output"]["findings"][1]["repro_probes"] = [1]
    saved.write_text(json.dumps(reused_probe), encoding="utf-8")
    assert load_audit_result(saved) is None

    fixed_no_probe = json.loads(res.model_dump_json())
    fixed_no_probe["output"]["findings"][0]["status"] = "fixed"
    fixed_no_probe["output"]["findings"][0]["repro_probes"] = []
    saved.write_text(json.dumps(fixed_no_probe), encoding="utf-8")
    assert load_audit_result(saved) is None

    # Downgrading a prior audit must_fix to a retested warning WITHOUT an executed probe must fail validation.
    retested_warn_no_probe = json.loads(res.model_dump_json())
    retested_warn_no_probe["output"]["findings"][0]["severity"] = "warning"
    retested_warn_no_probe["output"]["findings"][0]["retest"] = "looks fine"
    retested_warn_no_probe["output"]["findings"][0]["repro_probes"] = []
    saved.write_text(json.dumps(retested_warn_no_probe), encoding="utf-8")
    assert load_audit_result(saved) is None

    # Order-independent proof matching: [1],[1,2] and [1,2],[1] must both pass; [1,2],[1,2],[1,2] must fail.
    f_a = res.output.findings[0].model_copy(update={"id": "AUD-1", "repro_probes": [1]})
    f_b = res.output.findings[1].model_copy(
        update={"id": "AUD-2", "repro_probes": [1, 2]}
    )
    f_c = res.output.findings[1].model_copy(
        update={"id": "AUD-3", "repro_probes": [1, 2]}
    )
    ok_fwd, err_fwd = validate_audit_proofs(
        AuditOutput(summary="ok", findings=[f_a, f_b]), res.probes
    )
    ok_rev, err_rev = validate_audit_proofs(
        AuditOutput(summary="ok", findings=[f_b, f_a]), res.probes
    )
    assert ok_fwd is not None and not err_fwd
    assert ok_rev is not None and not err_rev

    bad_3, err_3 = validate_audit_proofs(
        AuditOutput(
            summary="bad",
            findings=[
                f_a.model_copy(update={"repro_probes": [1, 2]}),
                f_b,
                f_c,
            ],
        ),
        res.probes,
    )
    assert bad_3 is None and err_3


def test_cli_only_task_4_gate_pass_audit_caching_and_recheck(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    task = _make_cli_task(tmp_path, "kicad-like")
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
                        repro_probes=[1],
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
                    repro_probes=[1],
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

    async def fake_audit_assessor(model, t, directory, output, seconds, **kwargs):
        return output

    monkeypatch.setattr("cua_verifier.qa.review.audit_verifier", fake_audit)
    monkeypatch.setattr(
        "cua_verifier.qa.review.assess_audit_blockers", fake_audit_assessor
    )
    monkeypatch.setattr("cua_verifier.qa.review.discover_coverage", fake_cov)

    # Use a fresh report dir so run 1 starts with no prior report.
    out2 = tmp_path / "qa-cli-full"
    assert qa_main(["check", str(task), "--model", "m", "--report", str(out2)]) == 1
    rep1 = json.loads((out2 / "report.json").read_text(encoding="utf-8"))
    assert rep1["overall"] == "FAIL"
    assert rep1["preflight_status"] == "PASS"
    assert rep1["audit_status"] == "FAIL"
    assert rep1["review_status"] == "SKIPPED"
    assert rep1["skip_reasons"]["review"] == "audit failed"
    assert rep1["calibration_status"] == "SKIPPED"
    assert audit_calls[0]["prior_findings"] == []
    assert any(f["id"] == "AUD-1" and f["stage"] == "audit" for f in rep1["findings"])

    # With --run-all, Review runs even while Audit fails, keeping review_status independent.
    assert (
        qa_main(
            [
                "check",
                str(task),
                "--model",
                "m",
                "--review-only",
                "--run-all",
                "--report",
                str(out2),
            ]
        )
        == 1
    )
    rep_all = json.loads((out2 / "report.json").read_text(encoding="utf-8"))
    assert rep_all["audit_status"] == "FAIL"
    assert rep_all["review_status"] == "PASS"
    assert len(audit_calls) == 1  # Hit audit cache!

    # 3. Modify tests/verify.py -> cache misses, full audit rechecks prior AUD-1,
    #    and full CLI-only check achieves overall PASS WITHOUT --reference-image!
    (task / "tests/verify.py").write_text(
        "def grade(val: int) -> float:\n    return 1.0 if val > 10 else 0.0\n",
        encoding="utf-8",
    )
    assert qa_main(["check", str(task), "--model", "m", "--report", str(out2)]) == 0
    assert len(audit_calls) == 2
    last_ctx = audit_calls[-1]
    assert [f["id"] for f in last_ctx["prior_findings"]] == ["AUD-1"]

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
    assert "1 warning" in md
    assert "[CUA:" not in md
    assert "Oddish" not in md

    # Re-running again with no further edits hits the updated cache cleanly.
    assert (
        qa_main(
            ["check", str(task), "--model", "m", "--review-only", "--report", str(out2)]
        )
        == 0
    )
    assert len(audit_calls) == 2

    # --fresh ignores audit cache and passes any remaining open prior findings (none here).
    assert (
        qa_main(
            [
                "check",
                str(task),
                "--model",
                "m",
                "--review-only",
                "--fresh",
                "--report",
                str(out2),
            ]
        )
        == 0
    )
    assert len(audit_calls) == 3
    assert audit_calls[-1]["prior_findings"] == []

    # --fresh with an OPEN prior AUD-1 still passes AUD-1 for retest so it can be closed.
    out_fresh_open = tmp_path / "qa-report-fresh-open"
    open_calls: list[dict[str, Any]] = []

    async def fake_audit_open_then_fix(model, t, directory, context, seconds, **kwargs):
        open_calls.append(context)
        if len(open_calls) == 1:
            return _audit_res(
                findings=[
                    Finding(
                        id="1",
                        area="grading",
                        severity="must_fix",
                        title="False pass",
                        evidence="probe #1",
                        fix="fix it",
                        repro_probes=[1],
                    )
                ],
                summary="Found AUD-1.",
            )
        return _audit_res(
            findings=[
                Finding(
                    id="AUD-1",
                    area="grading",
                    severity="must_fix",
                    title="False pass",
                    evidence="probe #1",
                    fix="fix it",
                    status="fixed",
                    retest="probe #1 confirmed fixed",
                    repro_probes=[1],
                )
            ],
            summary="Closed AUD-1 on --fresh retest.",
        )

    monkeypatch.setattr(
        "cua_verifier.qa.review.audit_verifier", fake_audit_open_then_fix
    )
    assert (
        qa_main(
            [
                "check",
                str(task),
                "--model",
                "m",
                "--review-only",
                "--report",
                str(out_fresh_open),
            ]
        )
        == 1
    )
    assert (
        qa_main(
            [
                "check",
                str(task),
                "--model",
                "m",
                "--review-only",
                "--fresh",
                "--report",
                str(out_fresh_open),
            ]
        )
        == 0
    )
    assert [f["id"] for f in open_calls[-1]["prior_findings"]] == ["AUD-1"]

    # Attempting to downgrade an open AUD-1 must_fix to a warning with retest text
    # but NO executed repro_probes must keep severity=must_fix and FAIL audit.
    out_downgrade = tmp_path / "qa-report-downgrade"
    dg_calls = 0

    async def fake_audit_downgrade(model, t, directory, context, seconds, **kwargs):
        nonlocal dg_calls
        dg_calls += 1
        if dg_calls == 1:
            return _audit_res(
                findings=[
                    Finding(
                        id="1",
                        area="grading",
                        severity="must_fix",
                        title="False pass",
                        evidence="probe #1",
                        fix="fix it",
                        repro_probes=[1],
                    )
                ],
                summary="Found AUD-1.",
            )
        return _audit_res(
            findings=[
                Finding(
                    id="AUD-1",
                    area="grading",
                    severity="warning",
                    title="False pass",
                    evidence="probe #1",
                    fix="fix it",
                    retest="looks fine without probe",
                    repro_probes=[],
                )
            ],
            summary="Tried downgrading AUD-1 without probe.",
        )

    monkeypatch.setattr("cua_verifier.qa.review.audit_verifier", fake_audit_downgrade)
    assert (
        qa_main(
            [
                "check",
                str(task),
                "--model",
                "m",
                "--review-only",
                "--report",
                str(out_downgrade),
            ]
        )
        == 1
    )
    assert (
        qa_main(
            [
                "check",
                str(task),
                "--model",
                "m",
                "--review-only",
                "--fresh",
                "--report",
                str(out_downgrade),
            ]
        )
        == 1
    )
    rep_dg = json.loads((out_downgrade / "report.json").read_text(encoding="utf-8"))
    assert rep_dg["audit_status"] == "FAIL"
    assert rep_dg["overall"] == "FAIL"
    assert any(
        f["id"] == "AUD-1" and f["severity"] == "must_fix" for f in rep_dg["findings"]
    )

    # 4. Audit error rolls up INCOMPLETE cleanly (exit 2), including missing Docker runtime.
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
                "--review-only",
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
    assert rep_err["skip_reasons"]["review"] == "audit incomplete"
    assert rep_err["overall"] == "INCOMPLETE"

    async def no_docker_audit(*args, **kwargs):
        raise RuntimeError("Isolated Docker Python runtime unavailable")

    monkeypatch.setattr("cua_verifier.qa.review.audit_verifier", no_docker_audit)
    assert (
        qa_main(
            [
                "check",
                str(task),
                "--model",
                "m",
                "--review-only",
                "--fresh",
                "--report",
                str(out2),
            ]
        )
        == 2
    )
    rep_nodocker = json.loads((out2 / "report.json").read_text(encoding="utf-8"))
    assert rep_nodocker["audit_status"] == "INCOMPLETE"
    assert "Docker" in (rep_nodocker.get("audit_error") or "")

    # 5. CLI-only task rejects --calibrate-only cleanly with exit 2.
    assert (
        qa_main(
            ["check", str(task), "--calibrate-only", "--report", str(tmp_path / "cal")]
        )
        == 2
    )

    # 6. Invalid --params after a prior PASS overwrites the saved report with INCOMPLETE (no stale PASS).
    assert (
        qa_main(
            [
                "check",
                str(task),
                "--preflight-only",
                "--params",
                str(tmp_path / "missing-params.json"),
                "--report",
                str(out),
            ]
        )
        == 2
    )
    rep_stale = json.loads((out / "report.json").read_text(encoding="utf-8"))
    assert rep_stale["overall"] == "INCOMPLETE"
    assert "missing-params.json" in (rep_stale.get("error") or "")
    assert "INCOMPLETE" in (out / "report.md").read_text(encoding="utf-8")


def test_calibration_bash_output_matches_production_middle_clip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Default judge_output_max_chars matches production BashPolicy (4000, not 12000).
    assert (
        TaskRunConfig().judge_output_max_chars
        == BashPolicy().judge_output_max_chars
        == 4000
    )
    assert task_run_config(tmp_path).judge_output_max_chars == 4000

    # Long command output (7512 chars ending with RESULT: SAME) must keep the final result
    # via production middle-clipping instead of head-truncating at judge_output_max_chars.
    payload = ("X" * 7490 + "\nRESULT: SAME\n").encode("utf-8")
    captured_judge_output: list[str] = []

    async def fake_exec(cmd: str, limit: int = 12000) -> tuple[int, bytes]:
        if cmd == "show check":
            return 0, payload[:limit]
        return 0, b""

    async def fake_run_cua(target, rubric, out_dir, *, explorer, judge, policy, params):
        res = await run_guarded_bash("show check", explorer.bash_policy)
        captured_judge_output.append(
            res.format_for_judge(explorer.bash_policy.judge_output_max_chars)
        )
        return CuaReport(
            backend="desktop",
            explorer_model="m",
            judge_model="m",
            all_passed=True,
            reward=1.0,
            verdicts=[],
            sessions=[],
            provenance={"rubric_sha256": rubric.sha256},
        )

    monkeypatch.setattr(ch_mod, "run_cua", fake_run_cua)
    monkeypatch.setattr(ch_mod, "write_reward_outputs", lambda *a, **kw: 1.0)
    sess = SessionSpec(
        id="s1",
        description="g",
        criteria=[Criterion(id="c1", description="d")],
    )
    asyncio.run(
        grade_variant(
            fake_exec,
            sess,
            tmp_path / "run",
            "test:m",
            "true",
            {},
            allow=r"show check",
            judge_output=[r"show check"],
            run_config=TaskRunConfig(),
        )
    )

    assert len(captured_judge_output) == 1
    out_txt = captured_judge_output[0]
    assert "RESULT: SAME" in out_txt
    assert len(out_txt) <= 4100


def test_dispute_cli_flips_pass_preserves_audit_trail_and_withdraws(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "rep"
    out.mkdir()
    base = _make_report(
        task="demo-cli",
        task_kind="cli",
        revision="rev123",
        model="test:m",
        overall="FAIL",
        preflight_status="PASS",
        audit_status="FAIL",
        review_status="PASS",
        review_mode="static",
        calibration_status="SKIPPED",
        audit_summary="Found one edge case.",
        coverage_summary="Coverage checked.",
        findings=[
            Finding(
                id="AUD-001",
                area="grading",
                severity="must_fix",
                title="Architectural exception",
                evidence="Probe #1",
                fix="Do something",
                stage="audit",
                repro_probes=[1],
            ).model_dump(),
            Finding(
                id="AUD-002",
                area="alignment",
                severity="warning",
                title="Minor note",
                evidence="Obs",
                fix="Optional",
                stage="audit",
            ).model_dump(),
        ],
    )
    (out / "report.json").write_text(json.dumps(base, indent=2), encoding="utf-8")

    # Warnings and preflight cannot be disputed.
    assert qa_main(["dispute", str(out), "AUD-002", "--reason", "not blocking"]) == 2
    assert qa_main(["dispute", str(out), "PREFLIGHT", "--reason", "ignore"]) == 2
    capsys.readouterr()

    # Disputing the sole blocking audit finding flips OVERALL to PASS (manually verified).
    rc = qa_main(["dispute", str(out), "AUD-001", "--reason", "Expected oracle design"])
    assert rc == 0
    stdout = capsys.readouterr().out
    assert "PASS (manually verified)" in stdout
    assert "DISPUTED (MANUALLY WAIVED)" in stdout
    assert "Expected oracle design" in stdout
    assert "AUD-001" in load_disputes(out)

    saved = json.loads((out / "report.json").read_text(encoding="utf-8"))
    assert saved["overall"] == "PASS"
    assert saved["audit_status"] == "PASS"
    assert saved["manually_verified"] is True
    assert saved["disputes"]["AUD-001"]["reason"] == "Expected oracle design"
    md = (out / "report.md").read_text(encoding="utf-8")
    assert "## Disputed (manually waived)" in md
    assert "Expected oracle design" in md

    # Withdrawing restores FAIL and removes disputes.json.
    rc_w = qa_main(["dispute", str(out), "AUD-001", "--withdraw"])
    assert rc_w == 1
    assert not (out / "disputes.json").exists()
    reverted = json.loads((out / "report.json").read_text(encoding="utf-8"))
    assert reverted["overall"] == "FAIL"
    assert reverted["audit_status"] == "FAIL"
    assert reverted["manually_verified"] is False
    assert reverted["disputes"] == {}


def test_dispute_never_waives_preflight_or_calibration_and_stops_retest_spiral(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. Preflight FAIL and Calibration FAIL remain FAIL even when all audit/review findings are disputed.
    disputes = {
        "AUD-001": Dispute(
            finding_id="AUD-001",
            task="demo",
            stage="audit",
            title="Edge",
            reason="Waived",
            created_at="2026-12-24T00:00:00+00:00",
        )
    }
    rep_pre = _make_report(
        task="demo",
        task_kind="cli",
        revision="rev1",
        overall="FAIL",
        preflight_status="FAIL",
        audit_status="FAIL",
        review_status="PASS",
        calibration_status="SKIPPED",
        findings=[
            Finding(
                id="AUD-001",
                area="grading",
                severity="must_fix",
                title="Edge",
                evidence="P1",
                fix="F",
                stage="audit",
                repro_probes=[1],
            ).model_dump()
        ],
    )
    res_pre = apply_disputes(rep_pre, disputes)
    assert res_pre["audit_status"] == "PASS"
    assert res_pre["preflight_status"] == "FAIL"
    assert res_pre["overall"] == "FAIL"
    assert res_pre["manually_verified"] is False

    rep_cal = dict(rep_pre, preflight_status="PASS", calibration_status="FAIL")
    res_cal = apply_disputes(rep_cal, disputes)
    assert res_cal["overall"] == "FAIL"
    assert res_cal["manually_verified"] is False

    # 2. Iterative run_qa skips already-disputed IDs in prior_findings passed to the audit agent
    #    while keeping the disputed finding transparently visible in report.json.
    task = tmp_path / "cli-task"
    (task / "tests").mkdir(parents=True)
    (task / "instruction.md").write_text("Build CLI.\n", encoding="utf-8")
    (task / "tests" / "grade.py").write_text(
        "def ok(): return True\n", encoding="utf-8"
    )
    report_dir = tmp_path / "rep"
    report_dir.mkdir()
    prior_finding = Finding(
        id="AUD-001",
        area="grading",
        severity="must_fix",
        title="Contrived edge",
        evidence="Probe #1",
        fix="Fix it",
        stage="audit",
        repro_probes=[1],
    )
    (report_dir / "report.json").write_text(
        json.dumps(
            {
                "task": task.name,
                "revision": "old",
                "findings": [prior_finding.model_dump()],
            }
        ),
        encoding="utf-8",
    )
    save_disputes(
        report_dir,
        {
            "AUD-001": Dispute(
                finding_id="AUD-001",
                task=task.name,
                stage="audit",
                title=prior_finding.title,
                reason="Waived",
                created_at="2026-12-24T00:00:00+00:00",
            )
        },
    )

    seen_prior: list[list[dict[str, Any]]] = []

    async def fake_audit(model, t, directory, context, seconds, **kwargs):
        seen_prior.append(list(context.get("prior_findings", [])))
        return _audit_res(summary="No new defects.")

    async def fake_cov(*args, **kwargs):
        return _cli_cov()

    monkeypatch.setattr(rev_mod, "audit_verifier", fake_audit)
    monkeypatch.setattr(rev_mod, "discover_coverage", fake_cov)
    _stub_passing_preflight(monkeypatch)

    final = asyncio.run(run_qa(task, None, report_dir, model="test:m"))
    assert seen_prior == [[]], (
        "Disputed finding must not be re-injected as open prior blocker"
    )
    assert final["overall"] == "PASS"
    assert final["manually_verified"] is True
    assert "AUD-001" in final["disputes"]
    assert any(f["id"] == "AUD-001" for f in final["findings"])


def test_dispute_scopes_to_task_and_title_and_preserves_incomplete_or_skipped_gates(
    tmp_path: Path,
) -> None:
    # 1. Stale dispute for coverage/missing-1 ("Export PDF") must NOT waive a new finding
    #    with the same positional ID ("Delete account") or a different task.
    stale_disputes = {
        "coverage/missing-1": Dispute(
            finding_id="coverage/missing-1",
            task="task-a",
            stage="review",
            title="Missing check for Export PDF",
            reason="PDF export waived",
            created_at="2026-12-24T00:00:00+00:00",
        )
    }
    new_finding = Finding(
        id="coverage/missing-1",
        area="coverage",
        severity="must_fix",
        title="Missing check for Delete account",
        evidence="Core workflow missing",
        fix="Add test",
        stage="review",
    )
    rep_renamed = _make_report(
        task="task-a",
        task_kind="cli",
        revision="rev2",
        overall="FAIL",
        preflight_status="PASS",
        audit_status="PASS",
        review_status="FAIL",
        calibration_status="SKIPPED",
        coverage_summary="Checked.",
        findings=[new_finding.model_dump()],
    )
    res_renamed = apply_disputes(rep_renamed, stale_disputes)
    assert res_renamed["overall"] == "FAIL"
    assert res_renamed["review_status"] == "FAIL"
    assert res_renamed["manually_verified"] is False
    assert res_renamed["disputes"] == {}

    rep_other_task = dict(
        rep_renamed,
        task="task-b",
        findings=[
            new_finding.model_copy(
                update={"title": "Missing check for Export PDF"}
            ).model_dump()
        ],
    )
    res_other = apply_disputes(rep_other_task, stale_disputes)
    assert res_other["overall"] == "FAIL"
    assert res_other["disputes"] == {}

    # 2. INCOMPLETE review stays INCOMPLETE even if every open finding is disputed,
    #    and a CUA desktop report with empty sessions cannot become PASS.
    match_dispute = {
        "coverage/AUD-1": Dispute(
            finding_id="coverage/AUD-1",
            task="gui-task",
            stage="review",
            title="Minor gap",
            reason="Waived",
            created_at="2026-12-24T00:00:00+00:00",
        )
    }
    f_rev = Finding(
        id="coverage/AUD-1",
        area="coverage",
        severity="must_fix",
        title="Minor gap",
        evidence="Obs",
        fix="Fix",
        stage="review",
    ).model_dump()
    rep_inc = _make_report(
        task="gui-task",
        task_kind="cua",
        image="sha256:abc",
        revision="rev1",
        overall="INCOMPLETE",
        preflight_status="PASS",
        audit_status="PASS",
        review_status="INCOMPLETE",
        calibration_status="PASS",
        coverage_summary="Done.",
        sessions=[],
        findings=[f_rev],
    )
    res_inc = apply_disputes(rep_inc, match_dispute)
    assert res_inc["review_status"] == "INCOMPLETE"
    assert res_inc["overall"] == "INCOMPLETE"
    assert res_inc["manually_verified"] is False

    rep_empty_sess = dict(rep_inc, review_status="FAIL", overall="FAIL")
    res_empty_sess = apply_disputes(rep_empty_sess, match_dispute)
    assert res_empty_sess["review_status"] == "INCOMPLETE"
    assert res_empty_sess["overall"] == "INCOMPLETE"
    assert res_empty_sess["manually_verified"] is False

    # 3. Preflight-only (skipped review gate) never marks itself manually_verified and
    #    dispute_finding refuses disputing findings on skipped gates.
    rep_pre_only = _make_report(
        task="gui-task",
        task_kind="cua",
        mode="preflight",
        revision="rev1",
        overall="PASS",
        preflight_status="PASS",
        findings=[f_rev],
    )
    res_pre_only = apply_disputes(rep_pre_only, match_dispute)
    assert res_pre_only["manually_verified"] is False

    out = tmp_path / "skip_rep"
    out.mkdir()
    (out / "report.json").write_text(json.dumps(rep_pre_only), encoding="utf-8")
    with pytest.raises(ValueError, match="SKIPPED gate"):
        dispute_finding(out, "coverage/AUD-1", reason="Should fail")

    # 4. Malformed disputes.json lacking required scoping fields fails validation cleanly.
    bad_dir = tmp_path / "bad_disputes"
    bad_dir.mkdir()
    (bad_dir / "disputes.json").write_text(
        json.dumps(
            {
                "coverage/AUD-1": {
                    "finding_id": "coverage/AUD-1",
                    "reason": "Missing task/stage/title",
                    "created_at": "2026-12-24T00:00:00+00:00",
                }
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError):
        load_disputes(bad_dir)


def test_task_verify_naming_env_vars_and_skip_reasons(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TASK_QA_MODEL", "primary:m")
    monkeypatch.setenv("TASK_QA_IMAGE", "primary:img")
    ns_primary = build_parser().parse_args(["check", "some-task"])
    assert ns_primary.model == "primary:m"
    assert ns_primary.reference_image == "primary:img"

    # Unified "Task Verifier QA" header and plain-English SKIPPED reasons.
    cli_rep = _make_report(
        task="cli-demo",
        task_kind="cli",
        revision="rev1",
        overall="PASS",
        preflight_status="PASS",
        audit_status="PASS",
        review_status="PASS",
        review_mode="static",
        calibration_status="SKIPPED",
        skip_reasons={"calibration": "no CUA rubric"},
    )
    cli_txt = render(cli_rep)
    assert "cli-demo — Task Verifier QA" in cli_txt
    assert "Calibration    SKIPPED (no CUA rubric)" in cli_txt

    gui_rev = _make_report(
        task="gui-demo",
        task_kind="cua",
        mode="review",
        revision="rev1",
        overall="PASS",
        preflight_status="PASS",
        audit_status="PASS",
        review_status="PASS",
        review_mode="desktop",
        calibration_status="SKIPPED",
        skip_reasons={"calibration": "--review-only"},
    )
    gui_txt = render(gui_rev)
    assert "gui-demo — Task Verifier QA" in gui_txt
    assert "Calibration    SKIPPED (--review-only)" in gui_txt

    # CUA rubric lint failure must report (invalid rubric), never (no verifier code) or (--review-only).
    lint_fail_rep = _make_report(
        task="broken-gui",
        task_kind="cua",
        revision="invalid",
        overall="FAIL",
        preflight_status="FAIL",
        audit_status="SKIPPED",
        review_status="FAIL",
        calibration_status="SKIPPED",
        skip_reasons={"audit": "invalid rubric", "calibration": "invalid rubric"},
        lint_error="Bad TOML",
    )
    lint_txt = render(lint_fail_rep)
    assert "Audit          SKIPPED (invalid rubric)" in lint_txt
    assert "Calibration    SKIPPED (invalid rubric)" in lint_txt
    assert "no verifier code" not in lint_txt
    assert "--review-only" not in lint_txt


def test_preflight_packaging_hygiene_warns_non_blocking(tmp_path: Path) -> None:
    task = tmp_path / "clean-task"
    (task / "environment").mkdir(parents=True)
    (task / "solution").mkdir()
    (task / "tests").mkdir()
    (task / "task.toml").write_text('[task]\nname = "clean-task"\n')
    (task / "instruction.md").write_text("Build the tool.\n")
    (task / "tests/test.sh").write_text("#!/bin/sh\nexit 0\n")

    clean = check_packaging_hygiene(task)
    assert clean.name == "packaging"
    assert clean.status == "PASS"

    # Authoring provenance and local caches trigger a non-blocking WARN (Preflight stays PASS).
    (task / "README.md").write_text("Author notes; not shipped.\n")
    (task / "scripts").mkdir()
    (task / ".ruff_cache").mkdir()
    (task / "tests/test_verifier_qa.py").write_text("def test_x(): pass\n")
    (task / "tests/__pycache__").mkdir()

    dirty = check_packaging_hygiene(task)
    assert dirty.status == "WARN"
    for expected in (
        "README.md",
        "scripts/",
        ".ruff_cache/",
        "tests/test_verifier_qa.py",
        "__pycache__/",
    ):
        assert expected in dirty.detail

    pre, _, _ = run_preflight(task)
    assert pre.status == "PASS"
    pkg = next(c for c in pre.checks if c.name == "packaging")
    assert pkg.status == "WARN"


def test_default_report_dir_does_not_self_flag_packaging_or_promote_bare_task(
    tmp_path: Path,
) -> None:
    # 1. Instruction-only task with default report dir (TASK/experiment/task-qa) must stay SKIPPED.
    bare = tmp_path / "bare-task"
    bare.mkdir()
    (bare / "instruction.md").write_text("Only an instruction.\n")
    default_report = bare / "experiment/task-qa"

    rep = asyncio.run(run_qa(bare, None, default_report, preflight_only=True))
    assert rep["preflight_status"] == "SKIPPED"
    assert rep["overall"] == "INCOMPLETE"
    pkg = next(c for c in rep["preflight"]["checks"] if c["name"] == "packaging")
    assert pkg["status"] == "SKIPPED"

    # Re-running against the same default report dir must NOT warn about its own experiment/task-qa.
    rep2 = asyncio.run(run_qa(bare, None, default_report, preflight_only=True))
    assert rep2["preflight_status"] == "SKIPPED"
    pkg2 = next(c for c in rep2["preflight"]["checks"] if c["name"] == "packaging")
    assert pkg2["status"] == "SKIPPED"

    # 2. Clean task with default report dir gets packaging PASS (no self-warning).
    clean = tmp_path / "clean-task"
    (clean / "environment").mkdir(parents=True)
    (clean / "environment/Dockerfile").write_text("FROM python:3.13-slim\n")
    (clean / "solution").mkdir()
    (clean / "tests").mkdir()
    (clean / "task.toml").write_text('[task]\nname = "clean-task"\n')
    (clean / "instruction.md").write_text("Build it.\n")
    clean_rep = asyncio.run(
        run_qa(clean, None, clean / "experiment/task-qa", preflight_only=True)
    )
    assert clean_rep["preflight_status"] == "PASS"
    clean_pkg = next(
        c for c in clean_rep["preflight"]["checks"] if c["name"] == "packaging"
    )
    assert clean_pkg["status"] == "PASS"

    # 3. Nested caches are caught, and file symlinks in tests/ are not followed.
    (clean / "tests/sub/.ruff_cache").mkdir(parents=True)
    (clean / "tests/sub/.DS_Store").write_text("junk")
    ext = tmp_path / "outside.py"
    ext.write_text("x = 1\n")
    (clean / "tests/test_verifier_qa.py").symlink_to(ext)
    nested_pkg = check_packaging_hygiene(
        clean, ignore_paths=(clean / "experiment/task-qa",)
    )
    assert nested_pkg.status == "WARN"
    assert ".ruff_cache/" in nested_pkg.detail
    assert ".DS_Store" in nested_pkg.detail
    assert "tests/test_verifier_qa.py" not in nested_pkg.detail

    # Advisory packaging WARN alone on a task without substantive checks never promotes SKIPPED -> PASS.
    only_readme = tmp_path / "readme-only"
    only_readme.mkdir()
    (only_readme / "instruction.md").write_text("Only instruction.\n")
    (only_readme / "README.md").write_text("Notes.\n")
    pre_warn, _, _ = run_preflight(only_readme)
    assert pre_warn.status == "SKIPPED"


def test_cross_gate_finding_id_collision_cannot_waive_audit_blocker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    task = tmp_path / "collision-task"
    (task / "tests").mkdir(parents=True)
    (task / "instruction.md").write_text("Build CLI.\n")
    (task / "tests/grade.py").write_text("def grade(): return 1\n")
    report_dir = tmp_path / "rep"
    report_dir.mkdir()

    # Pre-existing open audit finding AUD-1.
    prior_audit = Finding(
        id="AUD-1",
        area="grading",
        severity="must_fix",
        title="Audit blocker",
        evidence="Probe #1",
        fix="Fix comparator",
        stage="audit",
        repro_probes=[1],
    )
    (report_dir / "report.json").write_text(
        json.dumps(
            {
                "task": task.name,
                "revision": "old",
                "findings": [prior_audit.model_dump()],
            }
        ),
        encoding="utf-8",
    )

    async def fake_audit(*args, **kwargs):
        return _audit_res(summary="Rechecked")

    # Coverage emits a DIFFERENT finding also using id="AUD-1".
    async def fake_cov(*args, **kwargs):
        return CoverageResult(
            output=CoverageOutput(
                summary="Coverage issue",
                workflows=[
                    WorkflowItem(
                        area="CLI",
                        workflow="Main command",
                        status="tested_deterministic",
                        evidence="tests/grade.py",
                    )
                ],
                findings=[
                    Finding(
                        id="AUD-1",
                        area="coverage",
                        severity="must_fix",
                        title="Unrelated coverage blocker",
                        evidence="instruction.md",
                        fix="Add check",
                    )
                ],
            ),
            actions=[],
        )

    monkeypatch.setattr(rev_mod, "audit_verifier", fake_audit)
    monkeypatch.setattr(rev_mod, "discover_coverage", fake_cov)
    _stub_passing_preflight(monkeypatch)

    rep = asyncio.run(run_qa(task, None, report_dir, model="test:m", run_all=True))
    (report_dir / "report.json").write_text(json.dumps(rep, indent=2), encoding="utf-8")
    ids = {f["id"] for f in rep["findings"]}
    assert "AUD-1" in ids
    assert "coverage/AUD-1" in ids
    assert rep["audit_status"] == "FAIL"
    assert rep["review_status"] == "FAIL"
    assert rep["overall"] == "FAIL"

    # Disputing only the coverage finding must leave audit_status FAIL and overall FAIL.
    after_one = dispute_finding(report_dir, "coverage/AUD-1", reason="Waived coverage")
    assert after_one["review_status"] == "PASS"
    assert after_one["audit_status"] == "FAIL"
    assert after_one["overall"] == "FAIL"

    # A review dispute must NEVER waive a later audit finding that shares the same ID and title.
    cross_gate_rep = _make_report(
        task=task.name,
        task_kind="cli",
        revision="rev2",
        overall="FAIL",
        preflight_status="PASS",
        audit_status="FAIL",
        review_status="PASS",
        calibration_status="SKIPPED",
        coverage_summary="ok",
        findings=[
            Finding(
                id="coverage/AUD-1",
                area="grading",
                severity="must_fix",
                title="Unrelated coverage blocker",
                evidence="Probe #1",
                fix="Fix",
                stage="audit",
                repro_probes=[1],
            ).model_dump()
        ],
    )
    checked = apply_disputes(cross_gate_rep, load_disputes(report_dir))
    assert checked["audit_status"] == "FAIL"
    assert checked["overall"] == "FAIL"
    assert checked["disputes"] == {}


def test_multistep_root_rejected_with_actionable_diagnostic(tmp_path: Path) -> None:
    root = tmp_path / "legacy-solver-port"
    (root / "steps/01-port").mkdir(parents=True)
    (root / "steps/02-verify").mkdir(parents=True)
    (root / "task.toml").write_text('[task]\nname = "legacy"\n')

    err = validate_task_dir(root)
    assert err is not None
    assert "multi-step" in err.lower()
    assert "01-port" in err and "02-verify" in err

    # Individual step dir with instruction.md is accepted.
    step1 = root / "steps/01-port"
    (step1 / "instruction.md").write_text("Port step 1.\n")
    assert validate_task_dir(step1) is None

    # Root with steps containing step tasks is STILL rejected even if root also has instruction.md.
    (root / "instruction.md").write_text("Top-level overview.\n")
    err_with_instr = validate_task_dir(root)
    assert err_with_instr is not None
    assert "multi-step" in err_with_instr.lower()


def test_calibration_production_policy_parity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stage = tmp_path / "tests/cua/cua_stage.sh"
    stage.parent.mkdir(parents=True)
    stage.write_text(
        """#!/usr/bin/env bash
cua-verify run \\
  --enable-bash --bash-user cuaobs \\
  --judge-bash-output '^/cua/bin/inspect [^;&|]+$' \\
  --block-pattern '/app/rebuild::blocked source tree' \\
  --judge-concurrency 7
""",
        encoding="utf-8",
    )
    cfg = task_run_config(tmp_path)
    assert cfg.has_stage_script is True
    assert cfg.enable_bash is True
    assert cfg.bash_user == "cuaobs"
    assert cfg.block_patterns == ("/app/rebuild::blocked source tree",)
    assert cfg.judge_output_patterns == (r"^/cua/bin/inspect [^;&|]+$",)
    assert cfg.policy.judge_concurrency == 7

    sess = SessionSpec(
        id="s1",
        description="g",
        criteria=[Criterion(id="c1", description="d")],
    )

    # Missing production --bash-user in reference image must fail calibration instead of running as root.
    async def exec_missing_user(cmd: str, limit: int = 12000) -> tuple[int, bytes]:
        if "id -u" in cmd:
            return 1, b""
        return 0, b""

    with pytest.raises(ValueError, match="Production --bash-user 'cuaobs'"):
        asyncio.run(
            grade_variant(
                exec_missing_user,
                sess,
                tmp_path / "out-missing",
                "test:m",
                "true",
                {},
                allow=r".*",
                judge_output=[r".*"],
                run_config=cfg,
            )
        )

    # When --bash-user exists, commands run under setpriv, production --block-pattern blocks /app/rebuild,
    # and production --judge-bash-output overrides wider proposed plan patterns.
    executed_cmds: list[str] = []
    policy_checks: dict[str, Any] = {}

    async def exec_with_user(cmd: str, limit: int = 12000) -> tuple[int, bytes]:
        executed_cmds.append(cmd)
        if "id -u" in cmd:
            return 0, b"10002\n10002\n/cua/home-obs\n"
        return 0, b"inspected ok\n"

    async def fake_run_cua(target, rubric, out_dir, *, explorer, judge, policy, params):
        bp = explorer.bash_policy
        policy_checks["blocked"] = bp.check("cat /app/rebuild/main.c")
        policy_checks["judge_inspect"] = bp.judge_sees_output("/cua/bin/inspect foo")
        policy_checks["judge_other"] = bp.judge_sees_output("echo secret")
        policy_checks["concurrency"] = policy.judge_concurrency
        await run_guarded_bash("/cua/bin/inspect foo", bp)
        return CuaReport(
            backend="desktop",
            explorer_model="m",
            judge_model="m",
            all_passed=True,
            reward=1.0,
            verdicts=[],
            sessions=[],
            provenance={"rubric_sha256": rubric.sha256},
        )

    monkeypatch.setattr(ch_mod, "run_cua", fake_run_cua)
    monkeypatch.setattr(ch_mod, "write_reward_outputs", lambda *a, **k: 1.0)
    asyncio.run(
        grade_variant(
            exec_with_user,
            sess,
            tmp_path / "out-ok",
            "test:m",
            "true",
            {},
            allow=r".*",
            judge_output=[r".*"],
            run_config=cfg,
        )
    )
    assert policy_checks["blocked"] == "blocked source tree"
    assert policy_checks["judge_inspect"] is True
    assert policy_checks["judge_other"] is False
    assert policy_checks["concurrency"] == 7
    assert any(
        "setpriv --reuid=10002 --regid=10002" in c
        and "PATH=/usr/local/bin:/usr/bin:/bin" in c
        and "USER=cuaobs" in c
        and "LOGNAME=cuaobs" in c
        and "/bin/sh -c" in c
        and "{ cd /cua/home-obs 2>/dev/null || cd /; } &&" in c
        for c in executed_cmds
    )

    # Empty allow must NOT silently disable production --enable-bash.
    executed_cmds.clear()
    asyncio.run(
        grade_variant(
            exec_with_user,
            sess,
            tmp_path / "out-empty-allow",
            "test:m",
            "true",
            {},
            allow="",
            judge_output=[],
            run_config=cfg,
        )
    )
    assert any("setpriv --reuid=10002 --regid=10002" in c for c in executed_cmds)

    # Trailing shell comment with apostrophe parses cleanly without falling back to unrestricted config.
    comment_task = tmp_path / "comment-stage"
    (comment_task / "tests/cua").mkdir(parents=True)
    (comment_task / "tests/cua/cua_stage.sh").write_text(
        "#!/usr/bin/env bash\ncua-verify run --enable-bash --bash-user cuaobs --block-pattern '/app/rebuild::blocked' # don't drop confinement\n",
        encoding="utf-8",
    )
    comment_cfg = task_run_config(comment_task)
    assert comment_cfg.policy_error is None
    assert comment_cfg.bash_user == "cuaobs"
    assert comment_cfg.block_patterns == ("/app/rebuild::blocked",)

    # Unresolved or dangling --bash-user must fail closed (policy_error), never fall back to root.
    for case_name, stage_line in (
        ("unresolved-stage", 'cua-verify run --enable-bash --bash-user "$OBSERVER"\n'),
        ("dangling-stage", "cua-verify run --enable-bash --bash-user\n"),
        ("flag-as-user-stage", "cua-verify run --bash-user --enable-bash\n"),
    ):
        bad_task = tmp_path / case_name
        (bad_task / "tests/cua").mkdir(parents=True)
        (bad_task / "tests/cua/cua_stage.sh").write_text(
            f"#!/usr/bin/env bash\n{stage_line}",
            encoding="utf-8",
        )
        bad_cfg = task_run_config(bad_task)
        assert bad_cfg.policy_error is not None
        with pytest.raises(ValueError, match="production --bash-user"):
            asyncio.run(
                grade_variant(
                    exec_with_user,
                    sess,
                    tmp_path / f"out-{case_name}",
                    "test:m",
                    "true",
                    {},
                    allow=r".*",
                    judge_output=[],
                    run_config=bad_cfg,
                )
            )


def test_fresh_preflight_keeps_disputed_audit_trail_and_next_step_guard(
    tmp_path: Path,
) -> None:
    task = tmp_path / "dispute-fresh"
    (task / "environment").mkdir(parents=True)
    (task / "environment/Dockerfile").write_text("FROM python:3.13-slim\n")
    (task / "tests").mkdir()
    (task / "instruction.md").write_text("Build it.\n")
    rep_dir = tmp_path / "rep"
    rep_dir.mkdir()

    f = Finding(
        id="AUD-1",
        area="grading",
        severity="must_fix",
        title="Edge case",
        evidence="Probe #1",
        fix="Fix",
        stage="audit",
        repro_probes=[1],
    )
    (rep_dir / "report.json").write_text(
        json.dumps(
            _make_report(
                task=task.name,
                task_kind="cli",
                revision="rev1",
                overall="PASS",
                manually_verified=True,
                preflight_status="PASS",
                audit_status="PASS",
                review_status="PASS",
                calibration_status="SKIPPED",
                findings=[f.model_dump()],
            )
        ),
        encoding="utf-8",
    )
    save_disputes(
        rep_dir,
        {
            "AUD-1": Dispute(
                finding_id="AUD-1",
                task=task.name,
                stage="audit",
                title=f.title,
                reason="Intentional",
                created_at="2026-12-25T00:00:00+00:00",
            )
        },
    )
    rep = asyncio.run(run_qa(task, None, rep_dir, preflight_only=True, fresh=True))
    (rep_dir / "report.json").write_text(json.dumps(rep, indent=2), encoding="utf-8")
    assert "AUD-1" in rep["disputes"]
    assert any(item["id"] == "AUD-1" for item in rep["findings"])
    withdrawn = dispute_finding(rep_dir, "AUD-1", withdraw=True)
    assert withdrawn["disputes"] == {}
    assert any(item["id"] == "AUD-1" for item in withdrawn["findings"])

    # Report recommends live trials ONLY when Preflight/Audit/Review all pass.
    passing_cua = _make_report(
        task="demo-cua",
        task_kind="cua",
        mode="review",
        revision="rev1",
        overall="PASS",
        preflight_status="PASS",
        audit_status="PASS",
        review_status="PASS",
        review_mode="static",
        calibration_status="SKIPPED",
    )
    assert "Ready for live trials" in render(passing_cua, markdown=True)

    failed_audit_cua = dict(
        passing_cua, overall="FAIL", audit_status="FAIL", findings=[f.model_dump()]
    )
    assert "Ready for live trials" not in render(failed_audit_cua, markdown=True)

    incomplete_audit_cua = dict(
        passing_cua, overall="INCOMPLETE", audit_status="INCOMPLETE"
    )
    assert "Ready for live trials" not in render(incomplete_audit_cua, markdown=True)


def test_minimum_evidence_guards_subprocess_handling_and_multi_refkey(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. Multiple conflicting reference.sha256 digests must FAIL instead of checking only first.
    rk_task = tmp_path / "rk-task"
    (rk_task / "tests/verifier").mkdir(parents=True)
    (rk_task / "solution").mkdir()
    (rk_task / "solution/reference.key").write_text("secret\n")
    good_sha = hashlib.sha256(b"secret\n").hexdigest()
    bad_sha = "0" * 64
    (rk_task / "tests/verifier/reference.sha256").write_text(f"{good_sha}\n{bad_sha}\n")
    rk = check_reference_key(rk_task)
    assert rk.status == "FAIL"

    # 2. TASK_QA_PYTHON_IMAGE env var is honored.
    seen_img: list[str] = []
    monkeypatch.setenv("TASK_QA_PYTHON_IMAGE", "my-task-py:latest")
    monkeypatch.setattr(
        "cua_verifier.qa.desktop._inspect_image_id",
        lambda name: seen_img.append(name) or "sha256:" + "a" * 64,
    )
    assert resolve_python_image() == "sha256:" + "a" * 64
    assert seen_img == ["my-task-py:latest"]

    # 3. Zero-probe audit + exclusively uncertain workflows + subprocess error all produce INCOMPLETE.
    task = tmp_path / "ev-task"
    (task / "tests").mkdir(parents=True)
    (task / "instruction.md").write_text("Build it.\n")
    (task / "tests/grade.py").write_text("def ok(): return 1\n")

    async def zero_probe_audit(*args, **kwargs):
        return AuditResult(
            output=AuditOutput(summary="Looks fine", findings=[]),
            actions=[],
            probes=[],
        )

    async def all_uncertain_cov(*args, **kwargs):
        return CoverageResult(
            output=CoverageOutput(
                summary="Cannot inspect",
                workflows=[
                    WorkflowItem(
                        area="Core",
                        workflow="Main feature",
                        priority="core",
                        status="uncertain",
                        evidence="Not visible",
                    ),
                    WorkflowItem(
                        area="Secondary",
                        workflow="Version flag",
                        priority="secondary",
                        status="tested_deterministic",
                        evidence="tests/grade.py",
                    ),
                ],
                findings=[],
            ),
            actions=[],
        )

    monkeypatch.setattr(rev_mod, "audit_verifier", zero_probe_audit)
    monkeypatch.setattr(rev_mod, "discover_coverage", all_uncertain_cov)
    _stub_passing_preflight(monkeypatch)
    rep = asyncio.run(
        run_qa(task, None, tmp_path / "rep1", model="test:m", run_all=True)
    )
    assert rep["audit_status"] == "INCOMPLETE"
    assert rep["review_status"] == "INCOMPLETE"
    assert rep["overall"] == "INCOMPLETE"

    async def crashing_cov(*args, **kwargs):
        raise subprocess.CalledProcessError(1, ["docker", "run"])

    monkeypatch.setattr(rev_mod, "discover_coverage", crashing_cov)
    rep2 = asyncio.run(
        run_qa(task, None, tmp_path / "rep2", model="test:m", run_all=True)
    )
    assert rep2["review_status"] == "INCOMPLETE"
    assert rep2["coverage_error"] is not None


def test_packager_aware_preflight_and_unit_test_isolation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. Source checkout with scripts/package.sh gets WARN (not FAIL) for staged
    # reference_key and COPY inputs, while a packaged bundle without packager FAILS.
    src_task = tmp_path / "src-checkout"
    (src_task / "environment").mkdir(parents=True)
    (src_task / "tests/verifier").mkdir(parents=True)
    (src_task / "scripts").mkdir(parents=True)
    (src_task / "scripts/package.sh").write_text("#!/bin/sh\n", encoding="utf-8")
    (src_task / "environment/Dockerfile").write_text(
        "FROM python:3.13-slim\nCOPY vendor/archive.tar.gz /tmp/\n", encoding="utf-8"
    )
    (src_task / "tests/verifier/reference.sha256").write_text(
        "a" * 64 + "\n", encoding="utf-8"
    )

    df_src = check_dockerfile_sanity(src_task)
    assert df_src.status == "WARN"
    assert "package.sh" in df_src.detail
    rk_src = check_reference_key(src_task)
    assert rk_src.status == "WARN"
    assert "package.sh" in rk_src.detail

    # Removing the packager script simulates a packaged bundle: both must FAIL.
    (src_task / "scripts/package.sh").unlink()
    assert check_dockerfile_sanity(src_task).status == "FAIL"
    assert check_reference_key(src_task).status == "FAIL"

    # 2. run_isolated_pytest passes --init, unprivileged uid, and exec tmpfs,
    # and check_unit_tests strips Docker's platform warning from PASS detail.
    recorded: list[list[str]] = []

    def fake_run(cmd, **kwargs):
        recorded.append(list(cmd))
        return subprocess.CompletedProcess(
            cmd,
            0,
            stdout="12 passed in 1.23s\n",
            stderr=(
                "WARNING: The requested image's platform (linux/amd64) does not match "
                "the detected host platform (linux/arm64/v8) and no specific platform was requested\n"
            ),
        )

    monkeypatch.setattr("cua_verifier.qa.desktop.subprocess.run", fake_run)
    monkeypatch.setattr(
        "cua_verifier.qa.preflight.resolve_python_image", lambda img=None: "img:1"
    )
    (src_task / "tests/test_ok.py").write_text("def test_x(): assert True\n")
    ut = check_unit_tests(src_task)
    assert ut.status == "PASS"
    assert ut.detail == "12 passed in 1.23s"
    assert "--init" in recorded[0]
    assert "--user" in recorded[0] and "65534:65534" in recorded[0]
    assert "/tmp:rw,exec,mode=1777" in recorded[0]


def test_workflow_finding_dedup_and_large_tree_tools(tmp_path: Path) -> None:
    # 1. Explicit finding_id and exact workflow-substring deduplication prevent duplicate
    # coverage/missing-* findings WITHOUT letting overlapping words suppress a distinct workflow
    # (e.g., "Import a project archive" must never waive "Export a project archive").
    workflows = [
        WorkflowItem(
            area="CLI",
            workflow="Interactive REPL prompt history and multiline editing",
            priority="core",
            status="missing",
            evidence="Not tested",
            finding_id="COV-1",
        ),
        WorkflowItem(
            area="Archive",
            workflow="Import a project archive",
            priority="core",
            status="missing",
            evidence="No import test",
        ),
        WorkflowItem(
            area="Archive",
            workflow="Export a project archive",
            priority="core",
            status="missing",
            evidence="No export test",
        ),
    ]
    existing = [
        Finding(
            id="COV-1",
            area="grading",
            severity="must_fix",
            title="REPL untested",
            evidence="No tests cover interactive prompt.",
            fix="Add REPL tests.",
        ),
        Finding(
            id="COV-2",
            area="coverage",
            severity="must_fix",
            title="Missing archive import check",
            evidence="Import a project archive is absent from tests.",
            fix="Add archive import test.",
        ),
    ]
    enforced = rev_mod._enforce_workflow_findings(workflows, existing)
    ids = [f.id for f in enforced]
    assert "COV-1" in ids and "COV-2" in ids
    synthesized = [f for f in enforced if f.id.startswith("coverage/missing-")]
    assert len(synthesized) == 1
    assert "Export a project archive" in synthesized[0].title

    # 2. list_task_files preserves nested directory summaries + explicit truncation notice
    # even when shallow files exceed limit, and search_task_files honors anchored ^regex.
    big = tmp_path / "big-task"
    for i in range(10):
        p = big / f"tests/c{i:02d}.txt"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(
            f"case {i}\n" + ("def needle_fn():\n" if i == 7 else ""), encoding="utf-8"
        )
    nested = big / "tests/verifier/deep/grade.py"
    nested.parent.mkdir(parents=True, exist_ok=True)
    nested.write_text("def grade(): return 1\n", encoding="utf-8")

    list_files, search_files, _ = _make_static_tools(big)
    capped = list_files("", 5)
    assert len(capped) <= 5
    assert any("tests/verifier/" in entry and "1 files" in entry for entry in capped)
    assert any("more files truncated" in entry for entry in capped)

    hit = search_files(r"^def needle_fn", "tests")
    assert "tests/c07.txt:2: def needle_fn():" in hit


def test_calibration_reset_reapplies_variant_and_scoped_next_step(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. _ContainerTarget.reset() must re-apply variant_setup after reset_cmd on reruns
    # so evidence_reruns / defect_reruns never grade an unmutated stock submission.
    cmds: list[str] = []

    async def fake_exec(cmd: str, limit: int = 128_000) -> tuple[int, bytes]:
        cmds.append(cmd)
        return 0, b"ok"

    target = ch_mod._ContainerTarget(
        fake_exec,
        reset_cmd="/cua/bin/reset",
        variant_setup="sed -i 's/1/2/' /cua/sub/app.txt",
        kind="desktop",
        display=":99",
        width=1600,
        height=900,
    )
    asyncio.run(target.reset())  # 1st attempt: initial setup already ran -> no-op
    assert cmds == []

    asyncio.run(target.reset())  # 2nd attempt (rerun): reset_cmd + variant_setup!
    assert len(cmds) == 2
    assert "/cua/bin/reset" in cmds[0]
    assert "sed -i 's/1/2/' /cua/sub/app.txt" in cmds[1]

    # Direct callers without variant_setup only run reset_cmd on rerun (never replay setup).
    direct_cmds: list[str] = []

    async def direct_exec(cmd: str, limit: int = 128_000) -> tuple[int, bytes]:
        direct_cmds.append(cmd)
        return 0, b"ok"

    direct_target = ch_mod._ContainerTarget(
        direct_exec,
        reset_cmd="/cua/bin/reset",
        kind="desktop",
        display=":99",
        width=1600,
        height=900,
    )
    asyncio.run(direct_target.reset())
    asyncio.run(direct_target.reset())
    assert len(direct_cmds) == 1 and "/cua/bin/reset" in direct_cmds[0]

    # If variant re-setup fails after reset, reset() must raise TargetResetError loudly.
    async def failing_variant(cmd: str, limit: int = 128_000) -> tuple[int, bytes]:
        return (1, b"missing file") if "sed -i" in cmd else (0, b"ok")

    bad_target = ch_mod._ContainerTarget(
        failing_variant,
        reset_cmd="/cua/bin/reset",
        variant_setup="sed -i 's/1/2/' /cua/sub/app.txt",
        kind="desktop",
        display=":99",
        width=1600,
        height=900,
    )
    asyncio.run(bad_target.reset())
    with pytest.raises(ch_mod.TargetResetError, match="Variant re-setup"):
        asyncio.run(bad_target.reset())

    # 2. grade_variant executes setup and variant_setup in separate shells so variant
    # scripts are verified self-contained on attempt 1 (matching reruns).
    gv_cmds: list[str] = []

    async def gv_exec(cmd: str, limit: int = 128_000) -> tuple[int, bytes]:
        gv_cmds.append(cmd)
        return 0, b"ok"

    async def fake_run_cua(target_arg, rubric, directory, **kwargs):
        return CuaReport(
            backend="pydantic_ai",
            explorer_model="m",
            judge_model="m",
            verdicts=[],
        )

    monkeypatch.setattr(ch_mod, "run_cua", fake_run_cua)
    monkeypatch.setattr(ch_mod, "write_reward_outputs", lambda r, d: None)
    session = SessionSpec(
        id="01-s",
        description="demo",
        criteria=[Criterion(id="c1", description="check")],
    )
    asyncio.run(
        grade_variant(
            gv_exec,
            session,
            tmp_path / "gv",
            "openai:gpt-4o",
            "echo base_setup",
            {},
            allow="",
            judge_output=[],
            variant_setup="echo variant_only",
        )
    )
    assert any("echo base_setup" in c and "echo variant_only" not in c for c in gv_cmds)
    assert any("echo variant_only" in c and "echo base_setup" not in c for c in gv_cmds)

    # 3. A scoped CUA run must NEVER recommend "Ready for live trials".
    scoped_cua = _make_report(
        task="demo-cua",
        revision="rev1",
        model="m",
        overall="INCOMPLETE",
        preflight_status="PASS",
        audit_status="SKIPPED",
        review_status="PASS",
        calibration_status="INCOMPLETE",
        task_kind="cua",
        selected={"errors.1"},
    )
    rendered = render(scoped_cua, markdown=True)
    assert "Ready for live trials" not in rendered
    assert "Scoped run only" in rendered


def test_stop_container_timeout_does_not_discard_results_and_desktop_sem(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from cua_verifier.qa import desktop as desk_mod

    # 1. A docker rm -f timeout in _stop_container must warn to stderr rather than raise out of finally:.
    def slow_rm(cmd, **kwargs):
        raise subprocess.TimeoutExpired(cmd, 30)

    monkeypatch.setattr(desk_mod.subprocess, "run", slow_rm)
    desk_mod._stop_container("cua-qa-stuck")
    assert "failed to remove container cua-qa-stuck" in capsys.readouterr().err

    # 2. Desktop coverage discovery shares the desktop concurrency semaphore with sessions.
    task = tmp_path / "cua-sem"
    (task / "tests/cua/sessions").mkdir(parents=True)
    (task / "instruction.md").write_text("Build app.\n")
    (task / "tests/cua/sessions/01-s.toml").write_text(
        '[cua]\ndescription = "S"\n\n[[criterion]]\nid = "c1"\ndescription = "Check"\n'
    )
    active = 0
    peak = 0

    async def fake_cov(*args, **kwargs):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.03)
        active -= 1
        return CoverageResult(
            output=CoverageOutput(
                summary="ok",
                workflows=[
                    WorkflowItem(
                        area="A",
                        workflow="W",
                        priority="core",
                        status="tested_cua",
                        evidence="e",
                    )
                ],
                findings=[],
            ),
            actions=[],
        )

    async def fake_visit(*args, **kwargs):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.03)
        active -= 1
        from cua_verifier.qa.models import Effect, SessionOutput, SessionResult

        return SessionResult(
            session_id="01-s",
            output=SessionOutput(
                effects=[
                    Effect(criterion_id="c1", frame=1, complete=True, observed="ok")
                ],
                findings=[],
                notes="ok",
            ),
            actions=[{"frame": 1, "file": "f1.png", "sha256": "0" * 64}],
            challenges=[],
        )

    monkeypatch.setattr(
        rev_mod, "ensure_desktop_image", lambda img: "sha256:" + "a" * 64
    )
    monkeypatch.setattr(rev_mod, "discover_coverage", fake_cov)
    monkeypatch.setattr(rev_mod, "visit_session", fake_visit)
    rep = asyncio.run(
        run_qa(
            task,
            None,
            tmp_path / "out",
            model="test:m",
            image="ref:img",
            concurrency=1,
            review_only=True,
        )
    )
    assert rep["review_status"] == "PASS"
    assert peak == 1


def test_audit_only_mode(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """--audit-only runs preflight + verifier audit, skips review/calibration, and validates flags."""
    with pytest.raises(SystemExit):
        qa_main(["check", "/tmp/x", "--audit-only", "--review-only"])
    with pytest.raises(SystemExit):
        qa_main(["check", "/tmp/x", "--audit-only", "--criterion", "c1"])
    with pytest.raises(SystemExit):
        qa_main(["check", "/tmp/x", "--audit-only", "--cases", "/tmp/c.jsonl"])

    # Task without verifier code returns INCOMPLETE rather than passing on preflight alone.
    bare = tmp_path / "bare-task"
    bare.mkdir()
    (bare / "instruction.md").write_text("# Task\n", encoding="utf-8")
    (bare / "environment").mkdir()
    (bare / "environment/Dockerfile").write_text("FROM scratch\n", encoding="utf-8")
    blocked = asyncio.run(
        run_qa(bare, None, tmp_path / "bare-out", model="test:m", audit_only=True)
    )
    assert blocked["overall"] == "INCOMPLETE"
    assert "no verifier code" in (blocked["error"] or "").lower()

    # CUA task runs preflight + audit only (never coverage/sessions/calibration) and reports PASS.
    task = tmp_path / "cua-audit"
    (task / "tests/cua/sessions").mkdir(parents=True)
    (task / "instruction.md").write_text("Build app.\n", encoding="utf-8")
    (task / "tests/cua/sessions/01-s.toml").write_text(
        '[cua]\ndescription = "S"\n\n[[criterion]]\nid = "c1"\ndescription = "Check"\n',
        encoding="utf-8",
    )
    (task / "tests/grade.py").write_text("def score(): return 1.0\n", encoding="utf-8")
    called = {"audit": 0, "coverage": 0, "session": 0, "snapshot": 0}

    async def fake_audit(*args, **kwargs):
        called["audit"] += 1
        return AuditResult(
            output=AuditOutput(summary="Audit clean", findings=[]),
            probes=[{"probe_id": 1, "code_sha256": "a" * 64, "rc": 0}],
        )

    async def fail_if_called(*args, **kwargs):
        called["coverage"] += 1
        raise AssertionError("Review/session must not run under --audit-only")

    monkeypatch.setattr(rev_mod, "audit_verifier", fake_audit)
    monkeypatch.setattr(rev_mod, "discover_coverage", fail_if_called)
    monkeypatch.setattr(rev_mod, "visit_session", fail_if_called)
    monkeypatch.setattr(
        rev_mod, "ensure_desktop_image", lambda img: "sha256:" + "b" * 64
    )
    monkeypatch.setattr(
        rev_mod,
        "write_snapshot",
        lambda *a, **kw: called.__setitem__("snapshot", called["snapshot"] + 1),
    )

    out_dir = tmp_path / "out-audit"
    rc = qa_main(
        [
            "check",
            str(task),
            "--model",
            "test:m",
            "--reference-image",
            "ref:img",
            "--audit-only",
            "--report",
            str(out_dir),
        ]
    )
    assert rc == 0
    assert called == {"audit": 1, "coverage": 0, "session": 0, "snapshot": 0}
    rep = json.loads((out_dir / "report.json").read_text(encoding="utf-8"))
    assert rep["mode"] == "audit"
    assert rep["overall"] == "PASS"
    assert rep["preflight_status"] == "PASS"
    assert rep["audit_status"] == "PASS"
    assert rep["review_status"] == "SKIPPED"
    assert rep["calibration_status"] == "SKIPPED"
    assert rep["skip_reasons"]["review"] == "--audit-only"
    assert rep["skip_reasons"]["calibration"] == "--audit-only"
    rendered = (out_dir / "report.md").read_text(encoding="utf-8")
    assert "AUDIT          PASS" in rendered
    assert "Review         SKIPPED (--audit-only)" in rendered
    assert "Calibration    SKIPPED (--audit-only)" in rendered
    assert (
        "Rerun without --audit-only to run coverage, sessions, and calibration."
        in rendered
    )

    # Prior open review blocker + cached calibration plan survive an image-less --audit-only run,
    # and the audit headline distinguishes carried-forward review blockers.
    seeded_plan = {
        "01-s": [
            {
                "setup": "true",
                "allow": "",
                "judge_output": [],
                "gcovr_summary": "",
                "cases": [
                    {
                        "case_id": "ok",
                        "criterion_id": "c1",
                        "expected": "pass",
                        "basis": "stock control",
                        "variant": "true",
                    },
                    {
                        "case_id": "bad",
                        "criterion_id": "c1",
                        "expected": "fail",
                        "basis": "broken control",
                        "variant": "false",
                    },
                ],
            }
        ]
    }
    rep["findings"] = [
        {
            "id": "coverage/M1",
            "stage": "review",
            "area": "coverage",
            "severity": "must_fix",
            "status": "open",
            "title": "Prior review blocker",
            "evidence": "e",
            "fix": "f",
        }
    ]
    rep["proposed_challenges"] = seeded_plan
    rep["proposed_challenges_meta"] = {
        "revision": rep["revision"],
        "params": {},
        "image": "sha256:" + "b" * 64,
    }
    (out_dir / "report.json").write_text(json.dumps(rep), encoding="utf-8")

    rc2 = qa_main(
        [
            "check",
            str(task),
            "--model",
            "test:m",
            "--audit-only",
            "--report",
            str(out_dir),
        ]
    )
    assert rc2 == 0
    rep2 = json.loads((out_dir / "report.json").read_text(encoding="utf-8"))
    assert [c["case_id"] for c in rep2["proposed_challenges"]["01-s"][0]["cases"]] == [
        "ok",
        "bad",
    ]
    assert rep2["proposed_challenges_meta"]["image"] == "sha256:" + "b" * 64
    rendered2 = (out_dir / "report.md").read_text(encoding="utf-8")
    assert (
        "AUDIT          PASS   (0 must_fix · 1 prior open review must_fix" in rendered2
    )
    assert "Prior open review findings (skipped under --audit-only)" in rendered2

    # CLI-only task next step omits CUA sessions/calibration.
    cli_task = tmp_path / "cli-audit"
    (cli_task / "tests").mkdir(parents=True)
    (cli_task / "instruction.md").write_text("Build CLI.\n", encoding="utf-8")
    (cli_task / "tests/grade.py").write_text(
        "def score(): return 1.0\n", encoding="utf-8"
    )
    cli_out = tmp_path / "cli-out"
    assert (
        qa_main(
            [
                "check",
                str(cli_task),
                "--model",
                "test:m",
                "--audit-only",
                "--report",
                str(cli_out),
            ]
        )
        == 0
    )
    cli_md = (cli_out / "report.md").read_text(encoding="utf-8")
    assert "Rerun without --audit-only to run coverage review." in cli_md
    assert "sessions, and calibration" not in cli_md

    # Invalid rubric under --audit-only --fresh keeps review SKIPPED and preserves prior disputed audit findings.
    rep2["findings"].append(
        {
            "id": "AUD-1",
            "stage": "audit",
            "area": "grading",
            "severity": "must_fix",
            "status": "open",
            "title": "Disputed audit item",
            "evidence": "e",
            "fix": "f",
        }
    )
    (out_dir / "report.json").write_text(json.dumps(rep2), encoding="utf-8")
    (out_dir / "disputes.json").write_text(
        json.dumps(
            {
                "AUD-1": {
                    "finding_id": "AUD-1",
                    "reason": "Expected behavior",
                    "task": task.name,
                    "title": "Disputed audit item",
                    "stage": "audit",
                    "created_at": "2026-01-01T00:00:00Z",
                }
            }
        ),
        encoding="utf-8",
    )
    (task / "tests/cua/sessions/01-s.toml").write_text(
        "not = [valid toml\n", encoding="utf-8"
    )
    rc3 = qa_main(
        [
            "check",
            str(task),
            "--model",
            "test:m",
            "--audit-only",
            "--fresh",
            "--report",
            str(out_dir),
        ]
    )
    assert rc3 == 1
    rep3 = json.loads((out_dir / "report.json").read_text(encoding="utf-8"))
    assert rep3["review_status"] == "SKIPPED"
    assert rep3["skip_reasons"]["review"] == "--audit-only"
    assert any(f["id"] == "AUD-1" for f in rep3["findings"])
    assert "AUD-1" in rep3["disputes"]

    # Malformed --params under --audit-only preserves mode="audit", disputes, and cached plans.
    rc4 = qa_main(
        [
            "check",
            str(task),
            "--model",
            "test:m",
            "--audit-only",
            "--params",
            "{not-json",
            "--report",
            str(out_dir),
        ]
    )
    assert rc4 == 2
    rep4 = json.loads((out_dir / "report.json").read_text(encoding="utf-8"))
    assert rep4["mode"] == "audit"
    assert "AUD-1" in rep4["disputes"]
    assert rep4["proposed_challenges_meta"]["image"] == "sha256:" + "b" * 64

    # Runtime audit error under --audit-only --fresh also preserves prior disputed audit findings.
    (task / "tests/cua/sessions/01-s.toml").write_text(
        '[cua]\ndescription = "S"\n\n[[criterion]]\nid = "c1"\ndescription = "Check"\n',
        encoding="utf-8",
    )

    async def failing_audit(*args, **kwargs):
        raise RuntimeError("auditor unavailable")

    monkeypatch.setattr(rev_mod, "audit_verifier", failing_audit)
    rc5 = qa_main(
        [
            "check",
            str(task),
            "--model",
            "test:m",
            "--audit-only",
            "--fresh",
            "--report",
            str(out_dir),
        ]
    )
    assert rc5 == 2
    rep5 = json.loads((out_dir / "report.json").read_text(encoding="utf-8"))
    assert rep5["audit_status"] == "INCOMPLETE"
    assert any(f["id"] == "AUD-1" for f in rep5["findings"])
    assert "AUD-1" in rep5["disputes"]


def test_modal_backend_routing_and_tar_packaging(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Modal backend builds/caches modal:<id> images, skips caches in tar, and accepts concurrency up to 32."""
    import io
    import tarfile
    from types import SimpleNamespace

    from cua_verifier.qa import modal_backend as mb

    # CLI accepts --backend modal and --concurrency 32, rejects 33.
    with pytest.raises(SystemExit):
        qa_main(["check", str(tmp_path), "--concurrency", "33"])

    # _tar_task_bytes skips __pycache__, .git, experiment, and symlinks.
    task = tmp_path / "modal-task"
    (task / "tests/verifier").mkdir(parents=True)
    (task / "tests/verifier/__pycache__").mkdir(parents=True)
    (task / "experiment").mkdir(parents=True)
    (task / "instruction.md").write_text("# Task\n", encoding="utf-8")
    (task / "tests/verifier/run.py").write_text("print('ok')\n", encoding="utf-8")
    (task / "tests/verifier/__pycache__/run.cpython-313.pyc").write_bytes(b"pyc")
    (task / "experiment/report.json").write_text("{}", encoding="utf-8")
    (task / "tests/link.py").symlink_to(task / "tests/verifier/run.py")

    raw_tar = mb._tar_task_bytes(task)
    with tarfile.open(fileobj=io.BytesIO(raw_tar), mode="r") as tf:
        names = set(tf.getnames())
    assert "instruction.md" in names
    assert "tests/verifier/run.py" in names
    assert all("__pycache__" not in n for n in names)
    assert all(not n.startswith("experiment") for n in names)
    assert "tests/link.py" not in names

    # ensure_modal_image returns modal:<id> unchanged and builds Dockerfile via mocked SDK.
    assert mb.ensure_modal_image("modal:im-existing") == "modal:im-existing"

    built: list[tuple[Path, Path]] = []

    class FakeImage:
        object_id = "im-built-123"

        def build(self, app: object) -> None:
            return None

    def fake_from_dockerfile(df: Path, *, context_dir: Path) -> FakeImage:
        built.append((df, context_dir))
        return FakeImage()

    fake_modal = SimpleNamespace(
        App=SimpleNamespace(lookup=lambda name, **kw: ("app", name, kw)),
        Image=SimpleNamespace(
            from_dockerfile=fake_from_dockerfile,
            from_registry=lambda spec: FakeImage(),
            debian_slim=lambda **kw: FakeImage(),
        ),
    )
    monkeypatch.setattr(mb, "_import_modal", lambda: fake_modal)
    df = task / "tests/Dockerfile"
    df.write_text("FROM python:3.13-slim\n", encoding="utf-8")
    assert mb.ensure_modal_image(None, task=task) == "modal:im-built-123"
    assert built == [(df.resolve(), df.parent.resolve())]

    # ensure_desktop_image passes modal:<id> straight through without invoking Docker.
    from cua_verifier.qa import desktop as desk_mod

    assert desk_mod.ensure_desktop_image("modal:im-built-123") == "modal:im-built-123"


def test_modal_backend_safety_and_isolation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Modal failures never fall back to Docker, cap output memory, clean up on cancel, and restore tampered /task."""
    import threading
    from types import SimpleNamespace

    from cua_verifier.qa import modal_backend as mb
    from cua_verifier.qa import preflight as pre_mod

    # 1. Backend isolation: failed Modal resolution under --preflight-only returns INCOMPLETE without touching Docker.
    task = tmp_path / "modal-iso"
    (task / "tests").mkdir(parents=True)
    (task / "instruction.md").write_text("# Task\n", encoding="utf-8")
    (task / "tests/test_sample.py").write_text(
        "def test_ok():\n    assert True\n", encoding="utf-8"
    )
    monkeypatch.setattr(
        rev_mod,
        "ensure_desktop_image",
        lambda *a, **kw: (_ for _ in ()).throw(ValueError("modal auth failed")),
    )
    monkeypatch.setattr(
        pre_mod,
        "resolve_python_image",
        lambda *a, **kw: (_ for _ in ()).throw(
            AssertionError("Docker fallback must not run under --backend modal")
        ),
    )
    rep = asyncio.run(
        run_qa(
            task,
            None,
            tmp_path / "out",
            model="test:m",
            backend="modal",
            preflight_only=True,
        )
    )
    assert rep["overall"] == "INCOMPLETE"
    assert "modal auth failed" in (rep["error"] or "")
    unit_chk = next(c for c in rep["preflight"]["checks"] if c["name"] == "unit_tests")
    assert unit_chk["status"] == "SKIPPED"
    assert "Modal backend unavailable" in unit_chk["detail"]

    # 2. Unhandled Modal SDK exceptions normalize to OSError so preflight/CLI report cleanly.
    class FakeSdkError(RuntimeError):
        pass

    bad_modal = SimpleNamespace(
        App=SimpleNamespace(lookup=lambda name, **kw: ("app", name)),
        Image=SimpleNamespace(
            from_id=lambda _id: (_ for _ in ()).throw(FakeSdkError("image gone"))
        ),
        Sandbox=SimpleNamespace(create=lambda *a, **kw: None),
    )
    with pytest.raises(OSError, match="Modal Sandbox.create failed"):
        mb._create_sandbox(bad_modal, "im-bad", env={}, cpu=1.0, memory=512)

    # 3. _read_bounded caps stored bytes while draining the stream.
    chunks = [b"a" * 1000, b"b" * 1000, b"c" * 1000]
    assert mb._read_bounded(iter(chunks), 1200) == b"a" * 1000 + b"b" * 200

    # 4. Cancellation during sandbox startup terminates the late-created sandbox.
    started = threading.Event()
    release = threading.Event()
    terminated: list[str] = []

    class FakeSb:
        def terminate(self) -> None:
            terminated.append("closed")

    def slow_start(cancel_ev: threading.Event) -> object:
        started.set()
        release.wait(timeout=2.0)
        return FakeSb()

    async def _run_cancel() -> None:
        t = asyncio.create_task(mb._start_sandbox_cancellable(slow_start))
        while not started.is_set():
            await asyncio.sleep(0.01)
        t.cancel()
        with pytest.raises(asyncio.CancelledError):
            await t
        release.set()
        for _ in range(50):
            if terminated:
                break
            await asyncio.sleep(0.01)

    asyncio.run(_run_cancel())
    assert terminated == ["closed"]

    # 5. modal_python_sandbox restores /task from host tar if a probe tampers with /task.
    restored: list[bool] = []
    fingerprints = iter(["clean-hash", "tampered-hash", "clean-hash"])

    class FakeProc:
        def __init__(self, rc: int = 0) -> None:
            self._rc = rc
            self.stdin = SimpleNamespace(
                write=lambda _b: None, write_eof=lambda: None, drain=lambda: None
            )
            self.stdout = iter([b"ok"])
            self.stderr = iter([])

        def wait(self) -> int:
            return self._rc

    class ProbeSb:
        def exec(self, *args: Any, **kwargs: Any) -> FakeProc:
            return FakeProc(0)

        def terminate(self) -> None:
            return None

    monkeypatch.setattr(mb, "_import_modal", lambda: object())
    monkeypatch.setattr(mb, "_create_sandbox", lambda *a, **kw: ProbeSb())
    monkeypatch.setattr(mb, "_try_bind_ro", lambda sb, p: False)
    monkeypatch.setattr(mb, "_task_tree_fingerprint", lambda sb: next(fingerprints))

    def fake_stage(
        sb: Any, tar_b: bytes, dest: str, *, read_only: bool = False, wipe: bool = False
    ) -> None:
        if wipe:
            restored.append(True)

    monkeypatch.setattr(mb, "_stream_tar_into_sandbox", fake_stage)

    async def _run_probe_tamper() -> None:
        async with mb.modal_python_sandbox(task, "modal:im-1") as exec_py:
            rc, out, _ = await exec_py("print('hi')", probe_id=1)
            assert rc == 0 and out == "ok"

    asyncio.run(_run_probe_tamper())
    assert restored == [True]


def test_coverage_cache_validation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Coverage cache never reuses all-uncertain results or stale caches that omit open blockers."""
    task = tmp_path / "cov-cache-task"
    (task / "tests").mkdir(parents=True)
    (task / "task.toml").write_text(
        "[task]\nname = 'cov-cache-task'\n", encoding="utf-8"
    )
    (task / "instruction.md").write_text("# Task\nSave and Export.\n", encoding="utf-8")
    (task / "tests/grade.py").write_text("rev = 'A'\n", encoding="utf-8")
    report_dir = tmp_path / "report"

    invocations = 0
    mode = "save_only"

    async def fake_audit(*_args: Any, **_kwargs: Any) -> AuditResult:
        return AuditResult(
            output=AuditOutput(summary="clean", findings=[]),
            actions=[],
            probes=[ProbeRecord(probe_id=1, code_sha256="a" * 64, rc=0)],
        )

    async def scripted_cov(*_args: Any, **_kwargs: Any) -> CoverageResult:
        nonlocal invocations
        invocations += 1
        if mode == "save_only":
            wfs = [
                WorkflowItem(
                    area="CLI",
                    workflow="Save",
                    priority="core",
                    status="tested_deterministic",
                    evidence="tests/grade.py",
                )
            ]
        elif mode == "missing_export":
            wfs = [
                WorkflowItem(
                    area="CLI",
                    workflow="Save",
                    priority="core",
                    status="tested_deterministic",
                    evidence="tests/grade.py",
                ),
                WorkflowItem(
                    area="CLI",
                    workflow="Export",
                    priority="core",
                    status="missing",
                    evidence="Not tested",
                ),
            ]
        else:
            wfs = [
                WorkflowItem(
                    area="CLI",
                    workflow="Save",
                    priority="core",
                    status="uncertain",
                    evidence="Uncertain",
                )
            ]
        return CoverageResult(
            output=CoverageOutput(summary="checked", workflows=wfs, findings=[]),
            actions=[],
            source_coverage=[],
        )

    async def fake_assessor(_model, _task, _dir, cov_out, _sec, **_kw):
        return cov_out

    monkeypatch.setattr(rev_mod, "audit_verifier", fake_audit)
    monkeypatch.setattr(rev_mod, "discover_coverage", scripted_cov)
    monkeypatch.setattr(rev_mod, "assess_coverage_blockers", fake_assessor)
    monkeypatch.setattr(
        rev_mod,
        "run_preflight",
        lambda *a, **kw: (PreflightResult(status="PASS", checks=[]), None, None),
    )

    # 1. Rev A runs once and caches; immediate unchanged rerun hits cache.
    ra = asyncio.run(run_qa(task, None, report_dir, model="test:m"))
    rev_mod.write_report(report_dir, ra)
    assert ra["overall"] == "PASS" and invocations == 1
    ra2 = asyncio.run(run_qa(task, None, report_dir, model="test:m"))
    rev_mod.write_report(report_dir, ra2)
    assert invocations == 1

    # 2. Rev B reports synthesized missing-export blocker; immediate unchanged rerun hits cache.
    mode = "missing_export"
    (task / "tests/grade.py").write_text("rev = 'B'\n", encoding="utf-8")
    rb = asyncio.run(run_qa(task, None, report_dir, model="test:m"))
    rev_mod.write_report(report_dir, rb)
    assert rb["review_status"] == "FAIL" and invocations == 2
    rb2 = asyncio.run(run_qa(task, None, report_dir, model="test:m"))
    rev_mod.write_report(report_dir, rb2)
    assert invocations == 2

    # 3. Restoring Rev A while Export blocker is open must bypass A's stale cache to retest it.
    (task / "tests/grade.py").write_text("rev = 'A'\n", encoding="utf-8")
    ra_restored = asyncio.run(run_qa(task, None, report_dir, model="test:m"))
    rev_mod.write_report(report_dir, ra_restored)
    assert invocations == 3

    # 4. --fresh returning all-uncertain removes prior passing cache so next run cannot silently PASS.
    report_dir2 = tmp_path / "report2"
    mode = "save_only"
    (task / "tests/grade.py").write_text("rev = 'C'\n", encoding="utf-8")
    rc0 = asyncio.run(run_qa(task, None, report_dir2, model="test:m"))
    rev_mod.write_report(report_dir2, rc0)
    assert rc0["overall"] == "PASS" and invocations == 4
    mode = "all_uncertain"
    rc1 = asyncio.run(run_qa(task, None, report_dir2, model="test:m", fresh=True))
    rev_mod.write_report(report_dir2, rc1)
    assert rc1["review_status"] == "INCOMPLETE" and invocations == 5
    rc2 = asyncio.run(run_qa(task, None, report_dir2, model="test:m"))
    rev_mod.write_report(report_dir2, rc2)
    assert rc2["review_status"] == "INCOMPLETE" and invocations == 6

    # 5. Cached gzip archive helper compresses once on disk and reuses it.
    from cua_verifier.qa import modal_backend as mb_mod

    raw_tar = tmp_path / "sample.tar"
    raw_tar.write_bytes(b"hello world " * 1000)
    gz1 = mb_mod._cached_gzip_archive(raw_tar)
    mtime1 = gz1.stat().st_mtime_ns
    gz2 = mb_mod._cached_gzip_archive(raw_tar)
    assert gz1 == gz2 and gz2.stat().st_mtime_ns == mtime1
    assert gz1.read_bytes().startswith(b"\x1f\x8b")


def test_retry_budget_and_headless_container_coverage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QA agents retry transient 429s generously and CLI containers skip Xvfb."""
    from contextlib import asynccontextmanager

    from cua_verifier.qa import agents as ag_mod
    from pydantic_ai.capabilities import RetryOnModelErrors

    # 1. String-model QA agents get >= 7 retry attempts and >= 90s max_delay.
    agent = ag_mod._build_agent(
        "test",
        instructions="test",
        tools=[],
        output_type=CoverageOutput,
    )
    root_caps = getattr(agent.root_capability, "capabilities", ())
    retry_caps = [c for c in root_caps if isinstance(c, RetryOnModelErrors)]
    assert (
        retry_caps
        and retry_caps[0].max_attempts >= 7
        and retry_caps[0].max_delay >= 90.0
    )

    # 2. Headless CLI container coverage skips DISPLAY_START and rejects screenshots cleanly.
    task = tmp_path / "cli-task"
    (task / "tests").mkdir(parents=True)
    (task / "instruction.md").write_text("# CLI Task\n", encoding="utf-8")
    (task / "tests/grade.py").write_text("def grade(): return 1.0\n", encoding="utf-8")
    archive = tmp_path / "task.tar"
    archive.write_bytes(b"")

    seen_cmds: list[str] = []

    @asynccontextmanager
    async def fake_desktop(_archive: Path, _digest: str):
        async def fake_exec(cmd: str, limit: int = 12000) -> tuple[int, bytes]:
            seen_cmds.append(cmd)
            return 0, b"ok"

        yield fake_exec

    monkeypatch.setattr(ag_mod, "desktop", fake_desktop)

    captured_prompt: list[str] = []

    def _custom_model():
        from pydantic_ai.messages import ModelResponse, ToolCallPart
        from pydantic_ai.models.function import FunctionModel

        step = 0

        def fn(messages: list[Any], _info: Any) -> ModelResponse:
            nonlocal step
            step += 1
            if step == 1:
                captured_prompt.append(str(messages[0].parts[0].content))
                return ModelResponse(
                    parts=[
                        ToolCallPart(
                            "desktop_action",
                            {"command": "echo hi", "screenshot": True},
                        )
                    ]
                )
            return ModelResponse(
                parts=[
                    ToolCallPart(
                        "final_result",
                        {
                            "summary": "ok",
                            "workflows": [
                                {
                                    "area": "CLI",
                                    "workflow": "Run",
                                    "priority": "core",
                                    "status": "tested_deterministic",
                                    "evidence": "tests/grade.py",
                                }
                            ],
                            "findings": [],
                        },
                    )
                ]
            )

        return FunctionModel(fn)

    res = asyncio.run(
        ag_mod.discover_coverage(
            _custom_model(),
            task,
            tmp_path / "cov",
            {"task": "cli-task"},
            60,
            archive_path=archive,
            digest="modal:im-test",
            has_display=False,
        )
    )
    assert json.loads(captured_prompt[0])["mode"] == "live_container"
    assert not any("Xvfb" in cmd for cmd in seen_cmds)
    assert any("echo hi" in cmd for cmd in seen_cmds)
    assert not any("ImageGrab" in cmd or "import -window" in cmd for cmd in seen_cmds)
    assert res.output.summary == "ok"

    # 3. check_python_syntax catches SyntaxError and F821 undefined names under tests/.
    import shutil

    from cua_verifier.qa.preflight import check_python_syntax

    bad_syn = tmp_path / "bad-syn"
    (bad_syn / "tests").mkdir(parents=True)
    (bad_syn / "tests/broken.py").write_text("def f(:\n    pass\n", encoding="utf-8")
    assert check_python_syntax(bad_syn).status == "FAIL"

    bad_name = tmp_path / "bad-name"
    (bad_name / "tests").mkdir(parents=True)
    (bad_name / "tests/missing_sys.py").write_text(
        "def run():\n    return sys.executable\n", encoding="utf-8"
    )
    chk_name = check_python_syntax(bad_name)
    if shutil.which("ruff"):
        assert chk_name.status == "FAIL" and "F821" in chk_name.detail
    else:
        assert chk_name.status == "PASS"

    good_py = tmp_path / "good-py"
    (good_py / "tests").mkdir(parents=True)
    (good_py / "tests/ok.py").write_text(
        "import sys\nX = (sys.executable, ExceptionGroup)\n", encoding="utf-8"
    )
    assert check_python_syntax(good_py).status == "PASS"


def test_apply_coverage_assessment_and_shared_findings() -> None:
    """Assessor drops already_tested, downgrades secondary, keeps shortcuts, and preserves shared findings."""
    from cua_verifier.qa.agents import apply_coverage_assessment
    from cua_verifier.qa.models import (
        CoverageAssessment,
        CoverageAssessmentItem,
        CoverageOutput,
        Finding,
        WorkflowItem,
    )

    out = CoverageOutput(
        workflows=[
            WorkflowItem(
                area="Editor",
                workflow="Save All across files",
                status="missing",
                priority="core",
                evidence="Not seen in rubric",
                finding_id="F-SAVEALL",
            ),
            WorkflowItem(
                area="CLI",
                workflow="Export STL via -o",
                status="missing",
                priority="core",
                evidence="Missed deterministic test",
                finding_id="F-STL",
            ),
            WorkflowItem(
                area="TUI",
                workflow="Interactive terminal chat",
                status="missing",
                priority="core",
                evidence="No TUI tests",
                finding_id="F-TUI",
            ),
            WorkflowItem(
                area="Editor",
                workflow="Shared gap secondary",
                status="missing",
                priority="core",
                evidence="Shared finding test",
                finding_id="F-SHARED",
            ),
            WorkflowItem(
                area="CLI",
                workflow="Shared gap real core",
                status="missing",
                priority="core",
                evidence="Shared finding real",
                finding_id="F-SHARED",
            ),
        ],
        findings=[
            Finding(
                id="F-SAVEALL",
                area="coverage",
                severity="must_fix",
                title="Missing Save All",
                evidence="e1",
                fix="f1",
            ),
            Finding(
                id="F-STL",
                area="coverage",
                severity="must_fix",
                title="Missing STL export",
                evidence="e2",
                fix="f2",
            ),
            Finding(
                id="F-TUI",
                area="coverage",
                severity="must_fix",
                title="Missing TUI",
                evidence="e3",
                fix="f3",
            ),
            Finding(
                id="F-SHARED",
                area="coverage",
                severity="must_fix",
                title="Shared blocker",
                evidence="e4",
                fix="f4",
            ),
        ],
        summary="initial",
    )
    assessment = CoverageAssessment(
        items=[
            CoverageAssessmentItem(
                area="Editor",
                workflow="Save All across files",
                verdict="secondary",
                evidence="Save is already tested in 02_editor.toml",
            ),
            CoverageAssessmentItem(
                area="CLI",
                workflow="Export STL via -o",
                verdict="already_tested",
                tested_status="tested_deterministic",
                evidence="tests/test_cli.py:42 tests -o out.stl",
            ),
            CoverageAssessmentItem(
                area="TUI",
                workflow="Interactive terminal chat",
                verdict="keep",
                evidence="Checked tests/: zero TUI coverage",
                shortcut="Shipping a CLI-only stub with no TUI passes all tests",
            ),
            CoverageAssessmentItem(
                area="Editor",
                workflow="Shared gap secondary",
                verdict="secondary",
                evidence="Sub-action of tested workflow",
            ),
            CoverageAssessmentItem(
                area="CLI",
                workflow="Shared gap real core",
                verdict="keep",
                evidence="No test exists",
                shortcut="Omitting the entire CLI subcommand passes",
            ),
        ]
    )

    updated = apply_coverage_assessment(out, assessment)
    wf_by_name = {w.workflow: w for w in updated.workflows}
    assert wf_by_name["Save All across files"].priority == "secondary"
    assert wf_by_name["Save All across files"].status == "missing"
    assert wf_by_name["Export STL via -o"].status == "tested_deterministic"
    assert wf_by_name["Export STL via -o"].finding_id == ""
    assert wf_by_name["Interactive terminal chat"].priority == "core"
    assert wf_by_name["Interactive terminal chat"].status == "missing"

    f_by_id = {f.id: f for f in updated.findings}
    assert "F-STL" not in f_by_id
    assert f_by_id["F-SAVEALL"].severity == "warning"
    assert f_by_id["F-TUI"].severity == "must_fix"
    assert "CLI-only stub" in f_by_id["F-TUI"].evidence
    # Shared finding stays must_fix because another missing-core workflow still references it.
    assert f_by_id["F-SHARED"].severity == "must_fix"

    # Duplicate workflow assessments are rejected by model validation.
    with pytest.raises(ValueError, match="Assess each workflow only once"):
        CoverageAssessment(
            items=[
                CoverageAssessmentItem(
                    area="CLI",
                    workflow="Export STL via -o",
                    verdict="keep",
                    evidence="e",
                    shortcut="skip",
                ),
                CoverageAssessmentItem(
                    area="cli",
                    workflow="export stl via -o",
                    verdict="already_tested",
                    tested_status="tested_deterministic",
                    evidence="e",
                ),
            ]
        )

    # Prior blockers cleared by already_tested / secondary record retest so _merge_findings closes them.
    from cua_verifier.qa.review import _merge_findings

    updated_prior = apply_coverage_assessment(
        out,
        assessment,
        prior_finding_ids={"coverage/F-STL", "coverage/F-SAVEALL"},
    )
    merged = _merge_findings(
        [
            Finding(
                id="coverage/F-STL",
                area="coverage",
                severity="must_fix",
                title="Missing STL export",
                evidence="e2",
                fix="f2",
            ),
            Finding(
                id="coverage/F-SAVEALL",
                area="coverage",
                severity="must_fix",
                title="Missing Save All",
                evidence="e1",
                fix="f1",
            ),
        ],
        [
            f.model_copy(update={"id": f"coverage/{f.id}"})
            for f in updated_prior.findings
        ],
    )
    m_by_id = {f.id: f for f in merged}
    assert m_by_id["coverage/F-STL"].status == "fixed"
    assert m_by_id["coverage/F-SAVEALL"].severity == "warning"


def test_exercise_deduplicates_shared_session_variants(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Multiple criteria sharing the same (session, variant) run Explorer+Judge only once."""
    import time
    from contextlib import asynccontextmanager

    from cua_verifier.qa import challenge as ch_mod
    from cua_verifier.qa.models import Challenges, Variant
    from cua_verifier.schema import (
        Criterion,
        CriterionVerdict,
        CuaReport,
        Rubric,
        SessionSpec,
    )

    session = SessionSpec(
        id="main_window",
        criteria=[
            Criterion(
                id="main_window.1",
                type="rubric",
                description="First check",
                levels=["fail", "partial", "pass"],
            ),
            Criterion(
                id="main_window.2",
                type="rubric",
                description="Second check",
                levels=["fail", "partial", "pass"],
            ),
        ],
    )
    rubric = Rubric(sessions=[session])
    plan = Challenges(
        setup="true",
        cases=[
            Variant(
                case_id="work_1",
                criterion_id="main_window.1",
                expected="pass",
                basis="clean ref",
                variant="true",
            ),
            Variant(
                case_id="work_2",
                criterion_id="main_window.2",
                expected="pass",
                basis="clean ref",
                variant="true",
            ),
            Variant(
                case_id="bad_1",
                criterion_id="main_window.1",
                expected="fail",
                basis="breaks 1",
                variant="touch /tmp/break1",
            ),
            Variant(
                case_id="bad_2",
                criterion_id="main_window.2",
                expected="fail",
                basis="breaks 2",
                variant="touch /tmp/break2",
            ),
        ],
    )

    calls: list[str] = []

    @asynccontextmanager
    async def fake_desktop(_archive: Path, _digest: str):
        async def _exec(cmd: str, _max_bytes: int = 1024):
            return 0, b""

        yield _exec

    async def fake_grade_variant(
        _execute,
        sess: SessionSpec,
        directory: Path,
        _model: str,
        _setup: str,
        _params: dict[str, Any],
        **_kw: Any,
    ) -> CuaReport:
        variant_setup = str(_kw.get("variant_setup", ""))
        calls.append(variant_setup)
        v1 = "fail" if "break1" in variant_setup else "pass"
        v2 = "fail" if "break2" in variant_setup else "pass"
        rep = CuaReport(
            backend="test",
            explorer_model="test",
            provenance={"rubric_sha256": Rubric(sessions=[sess]).sha256},
            verdicts=[
                CriterionVerdict(
                    criterion_id="main_window.1",
                    status=v1,
                    score=1.0 if v1 == "pass" else 0.0,
                    failure_source="none",
                    reason="ok",
                ),
                CriterionVerdict(
                    criterion_id="main_window.2",
                    status=v2,
                    score=1.0 if v2 == "pass" else 0.0,
                    failure_source="none",
                    reason="ok",
                ),
            ],
        )
        (directory / "reward-details.json").write_text(
            rep.model_dump_json(), encoding="utf-8"
        )
        return rep

    class _FakePromptOwner:
        def __init__(self, _model: str) -> None:
            self.system_prompt_sha256 = "abc"

    monkeypatch.setattr(ch_mod, "desktop", fake_desktop)
    monkeypatch.setattr(ch_mod, "grade_variant", fake_grade_variant)
    monkeypatch.setattr(ch_mod, "PydanticAiExplorer", _FakePromptOwner)
    monkeypatch.setattr(ch_mod, "MultimodalJudge", _FakePromptOwner)

    archive = tmp_path / "task.tar"
    archive.write_bytes(b"tar")
    rows = asyncio.run(
        ch_mod.exercise(
            plan,
            rubric,
            archive,
            "sha256:test",
            "shared",
            "test",
            tmp_path / "out",
            time.monotonic() + 300,
            {},
            concurrency=4,
        )
    )
    # 4 cases across 3 unique (session, variant) setups -> exactly 3 grade_variant calls!
    assert len(calls) == 3
    assert calls.count("true") == 1
    assert [(r.case_id, r.criterion_id, r.status) for r in rows] == [
        ("work_1", "main_window.1", "pass"),
        ("work_2", "main_window.2", "pass"),
        ("bad_1", "main_window.1", "fail"),
        ("bad_2", "main_window.2", "fail"),
    ]

    # When a cached group retries (e.g. one criterion had error) and the retry times out,
    # stale PASS rows from the moved cache must NOT survive with broken report paths.
    async def timeout_grade_variant(*_a: Any, **_kw: Any) -> CuaReport:
        raise TimeoutError("simulated timeout")

    monkeypatch.setattr(ch_mod, "grade_variant", timeout_grade_variant)
    # Mark only main_window.2 as error in the cached working report to force a retry.
    work_rep_path = tmp_path / "out" / rows[0].report
    work_rep = CuaReport.model_validate_json(work_rep_path.read_bytes())
    work_rep.verdicts[1].status = "error"
    work_rep_path.write_text(work_rep.model_dump_json(), encoding="utf-8")

    retried = asyncio.run(
        ch_mod.exercise(
            plan,
            rubric,
            archive,
            "sha256:test",
            "shared",
            "test",
            tmp_path / "out",
            time.monotonic() + 300,
            {},
            concurrency=4,
        )
    )
    assert retried[0].status == "error" and retried[0].report is None
    assert retried[1].status == "error" and retried[1].report is None


def test_parse_coverage_report_gcovr_and_lcov_and_leads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """parse_coverage_report handles gcovr JSON & LCOV, ranks top-10 zero-hit files, and integrates with run_qa."""
    import cua_verifier.qa.review as rev_mod
    from cua_verifier.qa.models import parse_coverage_report

    # 1. gcovr --json-summary with 12 zero-hit files + 1 covered file -> capped to top 10 by lines_total
    gcovr_payload = {
        "gcovr/summary_format_version": "0.6",
        "line_covered": 50,
        "line_total": 1000,
        "function_covered": 5,
        "function_total": 20,
        "branch_covered": 10,
        "branch_total": 40,
        "files": [
            {"filename": "/src/core/covered.cc", "line_covered": 50, "line_total": 100},
            *[
                {
                    "filename": f"/build/mod/zero_{i:02d}.cc",
                    "line_covered": 0,
                    "line_total": 10 + i * 5,
                }
                for i in range(12)
            ],
        ],
    }
    parsed_gcovr = parse_coverage_report(
        json.dumps(gcovr_payload).encode(), source="imported:gcovr.json"
    )
    assert parsed_gcovr.fmt == "gcovr"
    assert parsed_gcovr.total_files == 13
    assert [(m.label, m.hits, m.total, m.source) for m in parsed_gcovr.measures] == [
        ("Lines", 50, 1000, "imported:gcovr.json"),
        ("Functions", 5, 20, "imported:gcovr.json"),
        ("Branches", 10, 40, "imported:gcovr.json"),
    ]
    assert len(parsed_gcovr.zero_hit_files) == 10
    assert parsed_gcovr.zero_hit_files[0].path == "mod/zero_11.cc"
    assert parsed_gcovr.zero_hit_files[0].lines_total == 65
    assert parsed_gcovr.zero_hit_files[-1].path == "mod/zero_02.cc"

    # 2. LCOV .info with both explicit LF/LH and DA-only fallback + control-char sanitization
    lcov_text = "TN:\nSF:/app/packages/server/routes.ts\nFNF:4\nFNH:2\nLF:40\nLH:30\nend_of_record\nSF:/work/packages/server/unused_export.ts\x07\nDA:1,0\nDA:2,0\nDA:3,0\nend_of_record\nSF:/work/packages/server/bigger_unused.ts\nLF:80\nLH:0\nend_of_record"
    parsed_lcov = parse_coverage_report(lcov_text.encode(), source="imported:cov.info")
    assert parsed_lcov.fmt == "lcov"
    assert parsed_lcov.total_files == 3
    assert [(m.label, m.hits, m.total) for m in parsed_lcov.measures] == [
        ("Lines", 30, 123),
        ("Functions", 2, 4),
    ]
    assert [(z.path, z.lines_total) for z in parsed_lcov.zero_hit_files] == [
        ("packages/server/bigger_unused.ts", 80),
        ("packages/server/unused_export.ts", 3),
    ]

    # 3. Duplicate LCOV DA-only records merge properly (order-invariant with FNF:0/FNH:0);
    # distinct long paths sharing the same 197-char suffix do not collide.
    dup_lcov_a = (
        "SF:a.c\nDA:1,0\nend_of_record\nSF:a.c\nFNF:0\nFNH:0\nDA:1,1\nend_of_record\n"
    )
    dup_lcov_b = (
        "SF:a.c\nFNF:0\nFNH:0\nDA:1,1\nend_of_record\nSF:a.c\nDA:1,0\nend_of_record\n"
    )
    for payload in (dup_lcov_a, dup_lcov_b):
        merged_dup = parse_coverage_report(payload.encode(), source="imported:dup.info")
        assert merged_dup.total_files == 1
        assert [(m.label, m.hits, m.total) for m in merged_dup.measures] == [
            ("Lines", 1, 1)
        ]
        assert merged_dup.zero_hit_files == []

    suffix = "x/" * 105 + "leaf.c"
    long_lcov = f"SF:dir_a/{suffix}\nDA:1,0\nend_of_record\nSF:dir_b/{suffix}\nDA:1,1\nend_of_record\n"
    parsed_long = parse_coverage_report(long_lcov.encode(), source="imported:long.info")
    assert parsed_long.total_files == 2
    assert [(m.label, m.hits, m.total) for m in parsed_long.measures] == [
        ("Lines", 1, 2)
    ]
    assert len(parsed_long.zero_hit_files) == 1

    for bad_payload in (
        b"",
        b"SF:a.c\nLF:5\nLH:9\nend_of_record\n",
        b"SF:a.c\nLF:5\nLH:0\n",
        b"SF:a.c\nLF:40\nend_of_record\n",
        b"SF:a.c\nDA:1,1\nLF:1\nLH:0\nend_of_record\n",
        b"SF:a.c\nDA:-1,0\nend_of_record\n",
        b'{"gcovr/summary_format_version":"0.6","line_covered":1,"line_total":1,"files":[{"filename":"a.c","line_total":1}]}',
        b'{"gcovr/summary_format_version":"0.6","line_covered":1,"line_total":1,"files":"bad"}',
        b'{"files":' + b"[" * 10000,
    ):
        with pytest.raises(ValueError):
            parse_coverage_report(bad_payload)

    # 3b. --preflight-only also rejects missing/malformed --coverage-report cleanly
    bad_cov_file = tmp_path / "bad.json"
    bad_cov_file.write_bytes(b'{"files":' + b"[" * 10000)
    pre_task = tmp_path / "pre_cli_task"
    (pre_task / "tests").mkdir(parents=True)
    (pre_task / "instruction.md").write_text("# Task\nBuild CLI.\n", encoding="utf-8")
    (pre_task / "task.toml").write_text(
        "[verifier]\ntimeout_sec = 60\n", encoding="utf-8"
    )
    (pre_task / "tests" / "test.sh").write_text(
        "#!/bin/sh\necho 1 > /logs/verifier/reward.txt\n", encoding="utf-8"
    )
    pre_rep = asyncio.run(
        rev_mod.run_qa(
            pre_task,
            None,
            tmp_path / "pre_rep",
            preflight_only=True,
            coverage_report=bad_cov_file,
        )
    )
    assert pre_rep["overall"] == "INCOMPLETE" and pre_rep["error"]

    # 4. run_qa wires --coverage-report into discover_coverage context, cache key, and report["source_coverage"]
    task = tmp_path / "cli_task"
    (task / "tests").mkdir(parents=True)
    (task / "instruction.md").write_text("# Task\nBuild CLI.\n", encoding="utf-8")
    (task / "task.toml").write_text("[verifier]\ntimeout_sec = 60\n", encoding="utf-8")
    (task / "tests" / "test.sh").write_text(
        "#!/bin/sh\necho 1 > /logs/verifier/reward.txt\n", encoding="utf-8"
    )

    cov1 = tmp_path / "cov1.info"
    cov1.write_text(lcov_text, encoding="utf-8")
    cov2 = tmp_path / "cov2.info"
    cov2.write_text(
        lcov_text + "\nSF:/work/packages/server/extra.ts\nLF:99\nLH:0\nend_of_record\n",
        encoding="utf-8",
    )

    seen_contexts: list[dict[str, Any]] = []

    async def fake_audit(*_a: Any, **_kw: Any) -> AuditResult:
        return AuditResult(
            output=AuditOutput(findings=[], summary="clean"),
            actions=[],
            probes=[{"probe_id": 1, "code_sha256": "0" * 64, "rc": 0}],
        )

    async def fake_cov(
        _m: Any, _t: Path, _d: Path, ctx: dict[str, Any], _s: int, **_kw: Any
    ) -> CoverageResult:
        seen_contexts.append(ctx)
        return CoverageResult(
            output=CoverageOutput(
                workflows=[
                    WorkflowItem(
                        area="coverage",
                        workflow="CLI core",
                        priority="core",
                        status="tested_deterministic",
                        evidence="tests/test.sh",
                    )
                ],
                findings=[],
                summary="covered",
            ),
            actions=[],
        )

    monkeypatch.setattr(rev_mod, "audit_verifier", fake_audit)
    monkeypatch.setattr(rev_mod, "discover_coverage", fake_cov)

    rep_dir = tmp_path / "report"
    r1 = asyncio.run(
        rev_mod.run_qa(
            task,
            None,
            rep_dir,
            model="test-model",
            review_only=True,
            coverage_report=cov1,
        )
    )
    assert r1["overall"] == "PASS"
    assert len(seen_contexts) == 1
    assert seen_contexts[0]["imported_coverage"]["format"] == "lcov"
    assert (
        seen_contexts[0]["imported_coverage"]["zero_hit_files"][0]["path"]
        == "packages/server/bigger_unused.ts"
    )
    assert any(
        m["source"] == "imported:cov1.info" and m["hits"] == 30 and m["total"] == 123
        for m in r1["source_coverage"]
    )

    # Same coverage report hits cache; different coverage report invalidates cache and re-runs discover_coverage!
    asyncio.run(
        rev_mod.run_qa(
            task,
            None,
            rep_dir,
            model="test-model",
            review_only=True,
            coverage_report=cov1,
        )
    )
    assert len(seen_contexts) == 1
    r2 = asyncio.run(
        rev_mod.run_qa(
            task,
            None,
            rep_dir,
            model="test-model",
            review_only=True,
            coverage_report=cov2,
        )
    )
    assert len(seen_contexts) == 2
    assert (
        seen_contexts[1]["imported_coverage"]["zero_hit_files"][0]["path"]
        == "packages/server/extra.ts"
    )
    assert any(m["source"] == "imported:cov2.info" for m in r2["source_coverage"])


def test_audit_assessor_downgrades_overfit_and_keeps_real_blockers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Audit assessor downgrades clean-room-hostile findings to warning, keeps real bugs, and blocks stale cache on error."""
    import cua_verifier.qa.review as rev_mod
    from cua_verifier.qa.agents import apply_audit_assessment
    from cua_verifier.qa.models import AuditAssessment, AuditAssessmentItem

    raw_out = AuditOutput(
        findings=[
            Finding(
                id="AUD-01",
                area="isolation",
                severity="must_fix",
                title="Root writes inside candidate workspace",
                evidence="probe #1",
                fix="Write as worker UID",
                stage="audit",
                repro_probes=[1],
            ),
            Finding(
                id="AUD-02",
                area="grading",
                severity="must_fix",
                title="OpenAPI ignores 474 minimum/maximum/pattern annotations",
                evidence="probe #2",
                fix="Compare exact upstream regex patterns and numeric bounds",
                stage="audit",
                repro_probes=[2],
            ),
        ],
        summary="2 issues",
    )
    assessed = apply_audit_assessment(
        raw_out,
        AuditAssessment(
            items=[
                AuditAssessmentItem(
                    finding_id="AUD-01",
                    verdict="keep",
                    reason="Real symlink TOCTOU privilege flaw.",
                ),
                AuditAssessmentItem(
                    finding_id="AUD-02",
                    verdict="downgrade",
                    reason="Demanding exact upstream Zod pattern/min/max constraints breaks clean-room rebuilds.",
                ),
            ]
        ),
        prior_finding_ids={"AUD-02"},
    )
    by_id = {f.id: f for f in assessed.findings}
    assert by_id["AUD-01"].severity == "must_fix"
    assert "Assessor confirmed" in by_id["AUD-01"].evidence
    assert by_id["AUD-02"].severity == "warning"
    assert by_id["AUD-02"].retest is not None

    # Unprefixed "1" canonicalizes to "AUD-1" and carries retest metadata when downgraded;
    # incomplete or unknown assessment verdicts raise ValueError.
    unprefixed = AuditOutput(
        findings=[
            Finding(
                id="1",
                area="grading",
                severity="must_fix",
                title="Overfit check",
                evidence="probe #1",
                fix="Tighten",
                stage="audit",
                repro_probes=[1],
            )
        ],
        summary="1 issue",
    )
    downgraded_unprefixed = apply_audit_assessment(
        unprefixed,
        AuditAssessment(
            items=[
                AuditAssessmentItem(
                    finding_id="AUD-1", verdict="downgrade", reason="overfit"
                )
            ]
        ),
        prior_finding_ids={"AUD-1"},
    )
    assert downgraded_unprefixed.findings[0].id == "AUD-1"
    assert downgraded_unprefixed.findings[0].severity == "warning"
    assert downgraded_unprefixed.findings[0].retest is not None

    with pytest.raises(ValueError):
        apply_audit_assessment(unprefixed, AuditAssessment(items=[]))
    with pytest.raises(ValueError):
        apply_audit_assessment(
            unprefixed,
            AuditAssessment(
                items=[
                    AuditAssessmentItem(
                        finding_id="AUD-999", verdict="downgrade", reason="unknown"
                    )
                ]
            ),
        )

    # Duplicate canonical finding IDs in AuditAssessment are rejected
    with pytest.raises(ValueError):
        AuditAssessment(
            items=[
                AuditAssessmentItem(finding_id="AUD-01", verdict="keep", reason="a"),
                AuditAssessmentItem(finding_id="01", verdict="downgrade", reason="b"),
            ]
        )

    # When assess_audit_blockers fails, audit result is NOT cached (assessment_pending=True)
    task = tmp_path / "cli_task"
    (task / "tests").mkdir(parents=True)
    (task / "instruction.md").write_text("# Task\nBuild CLI.\n", encoding="utf-8")
    (task / "task.toml").write_text("[verifier]\ntimeout_sec = 60\n", encoding="utf-8")
    (task / "tests" / "test.sh").write_text(
        "#!/bin/sh\necho 1 > /logs/verifier/reward.txt\n", encoding="utf-8"
    )

    audit_calls = 0

    async def fake_audit(*_a: Any, **_kw: Any) -> AuditResult:
        nonlocal audit_calls
        audit_calls += 1
        return AuditResult(
            output=raw_out,
            actions=[],
            probes=[
                {"probe_id": 1, "code_sha256": "0" * 64, "rc": 0},
                {"probe_id": 2, "code_sha256": "1" * 64, "rc": 0},
            ],
        )

    async def failing_assessor(*_a: Any, **_kw: Any) -> AuditOutput:
        raise ValueError("Audit assessment mismatch (missing=['AUD-02'], unknown=[])")

    monkeypatch.setattr(rev_mod, "audit_verifier", fake_audit)
    monkeypatch.setattr(rev_mod, "assess_audit_blockers", failing_assessor)

    rep_dir = tmp_path / "rep"
    r1 = asyncio.run(
        rev_mod.run_qa(task, None, rep_dir, model="test-model", audit_only=True)
    )
    assert r1["audit_status"] == "FAIL"
    assert audit_calls == 1

    # Second run does NOT reuse the unassessed audit result, forwards prior_finding_ids, and caches PASS
    async def working_assessor(
        _m: Any,
        _t: Path,
        _d: Path,
        out: AuditOutput,
        _s: int,
        *,
        prior_finding_ids: set[str] = frozenset(),
        **_kw: Any,
    ) -> AuditOutput:
        return apply_audit_assessment(
            out,
            AuditAssessment(
                items=[
                    AuditAssessmentItem(
                        finding_id="AUD-01", verdict="downgrade", reason="ok"
                    ),
                    AuditAssessmentItem(
                        finding_id="AUD-02", verdict="downgrade", reason="ok"
                    ),
                ]
            ),
            prior_finding_ids=prior_finding_ids,
        )

    monkeypatch.setattr(rev_mod, "assess_audit_blockers", working_assessor)
    r2 = asyncio.run(
        rev_mod.run_qa(task, None, rep_dir, model="test-model", audit_only=True)
    )
    assert audit_calls == 2
    assert r2["audit_status"] == "PASS"

    # Third run hits the cached assessed PASS result cleanly
    r3 = asyncio.run(
        rev_mod.run_qa(task, None, rep_dir, model="test-model", audit_only=True)
    )
    assert audit_calls == 2
    assert r3["audit_status"] == "PASS"


def test_audit_exec_digest_ignores_cua_session_tomls(tmp_path: Path) -> None:
    from cua_verifier.qa.desktop import audit_exec_digest

    task = tmp_path / "hybrid-task"
    (task / "tests" / "cua" / "sessions").mkdir(parents=True)
    (task / "tests" / "verifier").mkdir(parents=True)
    (task / "instruction.md").write_text("# Task\n")
    (task / "task.toml").write_text('[task]\nname = "hybrid"\n')
    (task / "tests" / "cua" / "context.md").write_text("ctx v1\n")
    (task / "tests" / "cua" / "sessions" / "01_demo.toml").write_text("v1\n")
    (task / "tests" / "verifier" / "grade.py").write_text("x = 1\n")

    d1 = audit_exec_digest(task)
    # Editing CUA session TOML and CUA context must NOT change audit_exec_digest
    (task / "tests" / "cua" / "sessions" / "01_demo.toml").write_text("v2\n")
    (task / "tests" / "cua" / "context.md").write_text("ctx v2\n")
    assert audit_exec_digest(task) == d1
    # Editing deterministic verifier code MUST change audit_exec_digest
    (task / "tests" / "verifier" / "grade.py").write_text("x = 2\n")
    assert audit_exec_digest(task) != d1


def test_parallel_audit_fanout_merge_retest_and_partial_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cua_verifier.qa import review as rev_mod
    from cua_verifier.qa.agents import merge_audit_results
    from cua_verifier.qa.models import (
        AuditAssessment,
        AuditAssessmentItem,
        AuditOutput,
        AuditResult,
        Finding,
        ProbeRecord,
    )

    # 1. Unit-test merge_audit_results: disjoint probe offsets + collision-free AUD- IDs
    r_a = AuditResult(
        output=AuditOutput(
            findings=[
                Finding(
                    id="AUD-01",
                    stage="audit",
                    severity="must_fix",
                    area="grading",
                    title="Stub passes",
                    evidence="probe 1",
                    fix="fix 1",
                    repro_probes=[1],
                )
            ],
            summary="A done",
        ),
        probes=[ProbeRecord(probe_id=1, code_sha256="a1", rc=0)],
        actions=[{"probe_id": 1, "tool": "run_python"}],
    )
    r_b = AuditResult(
        output=AuditOutput(
            findings=[
                Finding(
                    id="AUD-01",
                    stage="audit",
                    severity="warning",
                    area="alignment",
                    title="Minor alignment",
                    evidence="probe 1",
                    fix="fix 2",
                    repro_probes=[1, 2],
                )
            ],
            summary="B done",
        ),
        probes=[
            ProbeRecord(probe_id=1, code_sha256="b1", rc=0),
            ProbeRecord(probe_id=2, code_sha256="b2", rc=0),
        ],
        actions=[
            {"probe_id": 1, "tool": "run_python"},
            {"probe_id": 2, "tool": "run_python"},
        ],
    )
    merged = merge_audit_results(
        [("grading_security", r_a), ("alignment_flakiness", r_b)]
    )
    assert [p.probe_id for p in merged.probes] == [1, 2, 3]
    assert [f.id for f in merged.output.findings] == ["AUD-01", "AUD-02"]
    assert merged.output.findings[0].repro_probes == [1]
    assert merged.output.findings[1].repro_probes == [2, 3]

    # 2. Fan-out in run_qa: 3 specialists run on fresh pass, fail-closed if 1 fails, and rerun switches to retest mode
    task = tmp_path / "big-cli-task"
    (task / "tests").mkdir(parents=True)
    (task / "instruction.md").write_text("# Task\nDo stuff\n")
    (task / "task.toml").write_text('[task]\nname = "big"\n')
    (task / "tests" / "test_outputs.py").write_text("def test_ok():\n    assert True\n")
    rep_dir = tmp_path / "report"

    seen_calls: list[tuple[str | None, str | None]] = []

    async def fail_one_specialist(
        _m: Any,
        _t: Path,
        _d: Path,
        ctx: dict[str, Any],
        _s: int,
        *,
        image: str | None = None,
    ) -> AuditResult:
        seen_calls.append((ctx.get("audit_mode"), ctx.get("audit_focus")))
        if ctx.get("audit_focus") == "semantic_coverage":
            raise TimeoutError("specialist 3 timed out")
        return AuditResult(
            output=AuditOutput(findings=[], summary="clean"),
            probes=[ProbeRecord(probe_id=1, code_sha256="p", rc=0)],
        )

    monkeypatch.setattr(rev_mod, "audit_verifier", fail_one_specialist)
    r_inc = asyncio.run(
        rev_mod.run_qa(
            task, None, rep_dir, model="test-model", audit_only=True, audit_workers=3
        )
    )
    assert r_inc["audit_status"] == "INCOMPLETE"
    assert len(seen_calls) == 3

    # Succeeding 3 specialists producing 1 blocker -> assessed once -> FAIL
    seen_calls.clear()

    async def ok_three_specialists(
        _m: Any,
        _t: Path,
        _d: Path,
        ctx: dict[str, Any],
        _s: int,
        *,
        image: str | None = None,
    ) -> AuditResult:
        seen_calls.append((ctx.get("audit_mode"), ctx.get("audit_focus")))
        if ctx.get("audit_focus") == "grading_security":
            return AuditResult(
                output=AuditOutput(
                    findings=[
                        Finding(
                            id="AUD-01",
                            stage="audit",
                            severity="must_fix",
                            area="grading",
                            title="Stub passes",
                            evidence="probe 1",
                            fix="fix stub",
                            repro_probes=[1],
                        )
                    ],
                    summary="found blocker",
                ),
                probes=[ProbeRecord(probe_id=1, code_sha256="g1", rc=0)],
            )
        return AuditResult(
            output=AuditOutput(findings=[], summary="clean"),
            probes=[ProbeRecord(probe_id=1, code_sha256="ok", rc=0)],
        )

    async def keep_assessor(
        _m: Any,
        _t: Path,
        _d: Path,
        out: AuditOutput,
        _s: int,
        *,
        prior_finding_ids: set[str] = frozenset(),
        prior_warning_ids: set[str] = frozenset(),
        **_kw: Any,
    ) -> AuditOutput:
        return rev_mod.apply_audit_assessment(
            out,
            AuditAssessment(
                items=[
                    AuditAssessmentItem(
                        finding_id=f.id, verdict="keep", reason="real bug"
                    )
                    for f in out.findings
                    if f.status == "open" and f.severity == "must_fix"
                ]
            ),
            prior_finding_ids=prior_finding_ids,
        )

    from cua_verifier.qa.agents import apply_audit_assessment

    monkeypatch.setattr(
        rev_mod, "apply_audit_assessment", apply_audit_assessment, raising=False
    )
    monkeypatch.setattr(rev_mod, "audit_verifier", ok_three_specialists)
    monkeypatch.setattr(rev_mod, "assess_audit_blockers", keep_assessor)
    r_fail = asyncio.run(
        rev_mod.run_qa(
            task, None, rep_dir, model="test-model", audit_only=True, audit_workers=3
        )
    )
    assert r_fail["audit_status"] == "FAIL"
    assert len(seen_calls) == 3
    rev_mod.write_report(rep_dir, r_fail)

    # Unchanged rerun hits audit cache (audit_verifier NOT invoked again)
    seen_calls.clear()
    r_cached = asyncio.run(
        rev_mod.run_qa(
            task, None, rep_dir, model="test-model", audit_only=True, audit_workers=3
        )
    )
    assert r_cached["audit_status"] == "FAIL"
    assert seen_calls == []

    # Modify verifier and rerun (not --fresh): must run 1 focused worker in retest mode!
    (task / "tests" / "test_outputs.py").write_text(
        "def test_ok():\n    assert 1 == 1\n"
    )
    seen_calls.clear()

    async def retest_fixed(
        _m: Any,
        _t: Path,
        _d: Path,
        ctx: dict[str, Any],
        _s: int,
        *,
        image: str | None = None,
    ) -> AuditResult:
        seen_calls.append((ctx.get("audit_mode"), ctx.get("audit_focus")))
        return AuditResult(
            output=AuditOutput(
                findings=[
                    Finding(
                        id="AUD-01",
                        stage="audit",
                        severity="must_fix",
                        status="fixed",
                        area="grading",
                        title="Stub passes",
                        evidence="probe 1",
                        fix="fix stub",
                        retest="Stub now scores 0.0",
                        repro_probes=[1],
                    )
                ],
                summary="retest clean",
            ),
            probes=[ProbeRecord(probe_id=1, code_sha256="r1", rc=0)],
        )

    monkeypatch.setattr(rev_mod, "audit_verifier", retest_fixed)
    r_pass = asyncio.run(
        rev_mod.run_qa(
            task, None, rep_dir, model="test-model", audit_only=True, audit_workers=3
        )
    )
    assert r_pass["audit_status"] == "PASS"
    assert seen_calls == [("retest", None)]


def test_parallel_audit_edge_cases_and_invariants(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cua_verifier.qa import review as rev_mod
    from cua_verifier.qa.agents import merge_audit_results
    from cua_verifier.qa.models import (
        AuditAssessment,
        AuditAssessmentItem,
        AuditOutput,
        AuditResult,
        Finding,
        ProbeRecord,
        audit_id_key,
    )

    # 1. audit_id_key normalizes case and leading zeros; Unicode superscripts do not crash merge
    assert audit_id_key("AUD-1") == audit_id_key("AUD-01") == audit_id_key("aud-01")
    assert audit_id_key("1") == audit_id_key("AUD-01")
    merged_unicode = merge_audit_results(
        [
            (
                "grading_security",
                AuditResult(
                    output=AuditOutput(
                        findings=[
                            Finding(
                                id="AUD-1",
                                stage="audit",
                                severity="must_fix",
                                area="grading",
                                title="Bug A",
                                evidence="see [probe #5]",
                                fix="fix A",
                                repro_probes=[5],
                            )
                        ],
                        summary="done",
                    ),
                    probes=[ProbeRecord(probe_id=5, code_sha256="p5", rc=0)],
                    actions=[{"probe_id": 5, "tool": "run_python"}],
                ),
            )
        ],
        reserved_finding_ids={"AUD-²"},
    )
    assert [p.probe_id for p in merged_unicode.probes] == [1]
    assert merged_unicode.output.findings[0].repro_probes == [1]
    assert "[probe #1]" in merged_unicode.output.findings[0].evidence
    assert merged_unicode.actions[0]["probe_id"] == 1

    # Invalid/missing repro_probes fail closed instead of shifting into another worker's probe
    with pytest.raises(ValueError, match="unknown probe_id"):
        merge_audit_results(
            [
                (
                    "grading_security",
                    AuditResult(
                        output=AuditOutput(
                            findings=[
                                Finding(
                                    id="AUD-01",
                                    stage="audit",
                                    severity="must_fix",
                                    area="grading",
                                    title="Bad probe ref",
                                    evidence="x",
                                    fix="y",
                                    repro_probes=[0],
                                )
                            ],
                            summary="bad",
                        ),
                        probes=[ProbeRecord(probe_id=1, code_sha256="p1", rc=0)],
                    ),
                )
            ]
        )

    # 2. Invalid audit_workers rejected upfront
    task = tmp_path / "edge-cli-task"
    (task / "tests").mkdir(parents=True)
    (task / "instruction.md").write_text("# Task\nDo work\n")
    (task / "task.toml").write_text('[task]\nname = "edge"\n')
    (task / "tests" / "test_outputs.py").write_text("def test_ok():\n    assert True\n")
    rep_dir = tmp_path / "report"

    for bad_workers in (0, -1, 2, 4):
        with pytest.raises(ValueError, match="audit_workers"):
            asyncio.run(
                rev_mod.run_qa(
                    task,
                    None,
                    rep_dir,
                    model="test-model",
                    audit_only=True,
                    audit_workers=bad_workers,
                )
            )

    # 3. Fresh audit with withheld prior warning AUD-01 does NOT collapse 3 fresh AUD-01 findings
    prior_warn_report = {
        "task": "edge-cli-task",
        "task_kind": "cli",
        "revision": "old-rev",
        "mode": "audit",
        "overall": "PASS",
        "audit_status": "PASS",
        "findings": [
            Finding(
                id="AUD-01",
                stage="audit",
                severity="warning",
                status="open",
                area="grading",
                title="Old warning",
                evidence="old",
                fix="old",
                repro_probes=[1],
            ).model_dump()
        ],
    }
    rev_mod.write_report(rep_dir, prior_warn_report)

    assessor_prior_warns: list[set[str]] = []

    async def three_fresh_aud01(
        _m: Any,
        _t: Path,
        _d: Path,
        ctx: dict[str, Any],
        _s: int,
        *,
        image: str | None = None,
    ) -> AuditResult:
        focus = ctx.get("audit_focus") or "single"
        return AuditResult(
            output=AuditOutput(
                findings=[
                    Finding(
                        id="AUD-01",
                        stage="audit",
                        severity="must_fix",
                        area="grading",
                        title=f"Fresh defect from {focus}",
                        evidence=f"proof from {focus} [probe #1]",
                        fix=f"fix {focus}",
                        repro_probes=[1],
                    )
                ],
                summary=focus,
            ),
            probes=[ProbeRecord(probe_id=1, code_sha256=f"sha-{focus}", rc=0)],
        )

    async def inspect_assessor(
        _m: Any,
        _t: Path,
        _d: Path,
        out: AuditOutput,
        _s: int,
        *,
        prior_finding_ids: set[str] = frozenset(),
        prior_warning_ids: set[str] = frozenset(),
        **_kw: Any,
    ) -> AuditOutput:
        assessor_prior_warns.append(set(prior_warning_ids))
        from cua_verifier.qa.agents import apply_audit_assessment

        return apply_audit_assessment(
            out,
            AuditAssessment(
                items=[
                    AuditAssessmentItem(
                        finding_id=f.id, verdict="keep", reason="distinct real bug"
                    )
                    for f in out.findings
                    if f.status == "open" and f.severity == "must_fix"
                ]
            ),
            prior_finding_ids=prior_finding_ids,
        )

    monkeypatch.setattr(rev_mod, "audit_verifier", three_fresh_aud01)
    monkeypatch.setattr(rev_mod, "assess_audit_blockers", inspect_assessor)
    r_fresh = asyncio.run(
        rev_mod.run_qa(
            task,
            None,
            rep_dir,
            model="test-model",
            audit_only=True,
            audit_workers=3,
            fresh=True,
        )
    )
    open_blockers = [
        f
        for f in r_fresh["findings"]
        if f["stage"] == "audit"
        and f["status"] == "open"
        and f["severity"] == "must_fix"
    ]
    assert len(open_blockers) == 3
    assert {f["id"] for f in open_blockers} == {"AUD-02", "AUD-03", "AUD-04"}
    assert assessor_prior_warns == [set()]

    # 4. Specialist failure cancels running siblings AND ValueError produces INCOMPLETE
    cancelled_siblings: list[str] = []

    async def fail_fast_and_cancel(
        _m: Any,
        _t: Path,
        _d: Path,
        ctx: dict[str, Any],
        _s: int,
        *,
        image: str | None = None,
    ) -> AuditResult:
        focus = ctx.get("audit_focus") or "single"
        if focus == "grading_security":
            await asyncio.sleep(0.01)
            raise ValueError("malformed specialist payload")
        try:
            await asyncio.sleep(5.0)
        except asyncio.CancelledError:
            cancelled_siblings.append(focus)
            raise
        return AuditResult(
            output=AuditOutput(findings=[], summary="ok"),
            probes=[ProbeRecord(probe_id=1, code_sha256="x", rc=0)],
        )

    monkeypatch.setattr(rev_mod, "audit_verifier", fail_fast_and_cancel)
    r_cancel = asyncio.run(
        rev_mod.run_qa(
            task,
            None,
            rep_dir,
            model="test-model",
            audit_only=True,
            audit_workers=3,
            fresh=True,
        )
    )
    assert r_cancel["audit_status"] == "INCOMPLETE"
    assert sorted(cancelled_siblings) == ["alignment_flakiness", "semantic_coverage"]

    # 5. Zero-probe specialist fails closed instead of caching PASS
    async def zero_probe_specialist(
        _m: Any,
        _t: Path,
        _d: Path,
        ctx: dict[str, Any],
        _s: int,
        *,
        image: str | None = None,
    ) -> AuditResult:
        if ctx.get("audit_focus") == "semantic_coverage":
            return AuditResult(output=AuditOutput(findings=[], summary="no probes"))
        return AuditResult(
            output=AuditOutput(findings=[], summary="ok"),
            probes=[ProbeRecord(probe_id=1, code_sha256="p", rc=0)],
        )

    monkeypatch.setattr(rev_mod, "audit_verifier", zero_probe_specialist)
    r_zero = asyncio.run(
        rev_mod.run_qa(
            task,
            None,
            rep_dir,
            model="test-model",
            audit_only=True,
            audit_workers=3,
            fresh=True,
        )
    )
    assert r_zero["audit_status"] == "INCOMPLETE"

    # 6. Cached fixed AUD-01 for defect A cannot close unrelated open blocker AUD-01 for defect B
    rep_dir2 = tmp_path / "report-id-collision"
    calls_v2: list[str] = []

    async def fix_defect_a(
        _m: Any,
        _t: Path,
        _d: Path,
        ctx: dict[str, Any],
        _s: int,
        *,
        image: str | None = None,
    ) -> AuditResult:
        calls_v2.append("run")
        return AuditResult(
            output=AuditOutput(
                findings=[
                    Finding(
                        id="AUD-01",
                        stage="audit",
                        severity="must_fix",
                        status="fixed",
                        area="grading",
                        title="Defect A",
                        evidence="probe 1",
                        fix="fix A",
                        retest="Defect A fixed",
                        repro_probes=[1],
                    )
                ],
                summary="fixed A",
            ),
            probes=[ProbeRecord(probe_id=1, code_sha256="a", rc=0)],
        )

    monkeypatch.setattr(rev_mod, "audit_verifier", fix_defect_a)
    r_a = asyncio.run(
        rev_mod.run_qa(
            task, None, rep_dir2, model="test-model", audit_only=True, audit_workers=1
        )
    )
    assert r_a["audit_status"] == "PASS"
    assert len(calls_v2) == 1

    # Now prior report has an OPEN blocker AUD-01 for Defect B on the same revision
    rev_mod.write_report(
        rep_dir2,
        {
            "task": "edge-cli-task",
            "task_kind": "cli",
            "revision": r_a["revision"],
            "mode": "audit",
            "overall": "FAIL",
            "audit_status": "FAIL",
            "findings": [
                Finding(
                    id="AUD-01",
                    stage="audit",
                    severity="must_fix",
                    status="open",
                    area="grading",
                    title="Defect B (completely different)",
                    evidence="probe 1",
                    fix="fix B",
                    repro_probes=[1],
                ).model_dump()
            ],
        },
    )

    async def keep_defect_b(
        _m: Any,
        _t: Path,
        _d: Path,
        ctx: dict[str, Any],
        _s: int,
        *,
        image: str | None = None,
    ) -> AuditResult:
        calls_v2.append("retest-b")
        return AuditResult(
            output=AuditOutput(
                findings=[
                    Finding(
                        id="AUD-01",
                        stage="audit",
                        severity="must_fix",
                        status="open",
                        area="grading",
                        title="Defect B (completely different)",
                        evidence="still broken",
                        fix="fix B",
                        repro_probes=[1],
                    )
                ],
                summary="B still open",
            ),
            probes=[ProbeRecord(probe_id=1, code_sha256="b", rc=0)],
        )

    monkeypatch.setattr(rev_mod, "audit_verifier", keep_defect_b)
    r_b = asyncio.run(
        rev_mod.run_qa(
            task, None, rep_dir2, model="test-model", audit_only=True, audit_workers=1
        )
    )
    assert calls_v2 == ["run", "retest-b"]
    assert r_b["audit_status"] == "FAIL"

    # 7. Live retest that rephrases the title when marking handed-in AUD-01 fixed DOES close AUD-01,
    #    while an unrelated open finding colliding on AUD-01 (no retest/fixed) gets a fresh ID
    async def live_open_collision_no_retest(
        _m: Any,
        _t: Path,
        _d: Path,
        ctx: dict[str, Any],
        _s: int,
        *,
        image: str | None = None,
    ) -> AuditResult:
        return AuditResult(
            output=AuditOutput(
                findings=[
                    Finding(
                        id="AUD-01",
                        stage="audit",
                        severity="warning",
                        status="open",
                        area="alignment",
                        title="Brand new unrelated warning",
                        evidence="probe 1",
                        fix="fix new",
                        repro_probes=[1],
                    )
                ],
                summary="brand new warning only",
            ),
            probes=[ProbeRecord(probe_id=1, code_sha256="ua", rc=0)],
        )

    monkeypatch.setattr(rev_mod, "audit_verifier", live_open_collision_no_retest)
    r_live_col = asyncio.run(
        rev_mod.run_qa(
            task,
            None,
            rep_dir2,
            model="test-model",
            audit_only=True,
            audit_workers=1,
            fresh=True,
        )
    )
    assert r_live_col["audit_status"] == "FAIL"
    assert any(
        f["id"] == "AUD-01" and f["status"] == "open" and "Defect B" in f["title"]
        for f in r_live_col["findings"]
    )
    assert any(
        f["id"] == "AUD-02"
        and f["severity"] == "warning"
        and "Brand new unrelated warning" in f["title"]
        for f in r_live_col["findings"]
    )

    async def live_retest_rephrased_title(
        _m: Any,
        _t: Path,
        _d: Path,
        ctx: dict[str, Any],
        _s: int,
        *,
        image: str | None = None,
    ) -> AuditResult:
        return AuditResult(
            output=AuditOutput(
                findings=[
                    Finding(
                        id="AUD-01",
                        stage="audit",
                        severity="must_fix",
                        status="fixed",
                        area="grading",
                        title="Defect B is no longer reproducible after fix",
                        evidence="probe 1",
                        fix="fix B",
                        retest="Verified Defect B now returns 0.0",
                        repro_probes=[1],
                    )
                ],
                summary="fixed B with rephrased title",
            ),
            probes=[ProbeRecord(probe_id=1, code_sha256="rb", rc=0)],
        )

    monkeypatch.setattr(rev_mod, "audit_verifier", live_retest_rephrased_title)
    r_rephrased = asyncio.run(
        rev_mod.run_qa(
            task,
            None,
            rep_dir2,
            model="test-model",
            audit_only=True,
            audit_workers=1,
            fresh=True,
        )
    )
    assert r_rephrased["audit_status"] == "PASS"
    assert [f["id"] for f in r_rephrased["findings"] if f["stage"] == "audit"] == [
        "AUD-01"
    ]
    assert r_rephrased["findings"][0]["status"] == "fixed"

    # 8. Canonical AUD-1 / aud-01 reconciles cleanly onto prior AUD-01 across cache & report merge
    rep_dir3 = tmp_path / "report-canon-reconcile"
    rev_mod.write_report(
        rep_dir3,
        {
            "task": "edge-cli-task",
            "task_kind": "cli",
            "revision": "prev",
            "mode": "audit",
            "overall": "FAIL",
            "audit_status": "FAIL",
            "findings": [
                Finding(
                    id="AUD-01",
                    stage="audit",
                    severity="must_fix",
                    status="open",
                    area="grading",
                    title="Empty output passes",
                    evidence="probe 1",
                    fix="reject empty",
                    repro_probes=[1],
                ).model_dump()
            ],
        },
    )

    async def fix_with_short_id(
        _m: Any,
        _t: Path,
        _d: Path,
        ctx: dict[str, Any],
        _s: int,
        *,
        image: str | None = None,
    ) -> AuditResult:
        return AuditResult(
            output=AuditOutput(
                findings=[
                    Finding(
                        id="aud-1",
                        stage="audit",
                        severity="must_fix",
                        status="fixed",
                        area="grading",
                        title="Empty output passes",
                        evidence="probe 1",
                        fix="reject empty",
                        retest="Verified empty output now returns 0.0",
                        repro_probes=[1],
                    )
                ],
                summary="closed",
            ),
            probes=[ProbeRecord(probe_id=1, code_sha256="c1", rc=0)],
        )

    monkeypatch.setattr(rev_mod, "audit_verifier", fix_with_short_id)
    r_canon = asyncio.run(
        rev_mod.run_qa(
            task, None, rep_dir3, model="test-model", audit_only=True, audit_workers=1
        )
    )
    assert r_canon["audit_status"] == "PASS"
    assert [f["id"] for f in r_canon["findings"] if f["stage"] == "audit"] == ["AUD-01"]
    assert r_canon["findings"][0]["status"] == "fixed"

    # 9. Visible prior warning AUD-01 does NOT collapse 3 unrelated specialist AUD-01 findings,
    #    and action output + summary rewrite [probe #N] consistently
    vis_prior = Finding(
        id="AUD-01",
        stage="audit",
        severity="warning",
        status="open",
        area="grading",
        title="Minor log verbosity warning",
        evidence="old",
        fix="old",
        repro_probes=[1],
    )
    s1 = AuditResult(
        output=AuditOutput(
            findings=[
                Finding(
                    id="AUD-01",
                    stage="audit",
                    severity="must_fix",
                    area="grading",
                    title="Stub binary passes",
                    evidence="proved by [probe #1]",
                    fix="fix 1",
                    repro_probes=[1],
                )
            ],
            summary="Found stub bug in [probe #1]",
        ),
        probes=[ProbeRecord(probe_id=1, code_sha256="s1", rc=0)],
        actions=[{"probe_id": 1, "output": "[probe #1] rc=0"}],
    )
    s2 = AuditResult(
        output=AuditOutput(
            findings=[
                Finding(
                    id="AUD-01",
                    stage="audit",
                    severity="must_fix",
                    area="alignment",
                    title="Rejects valid JSON schema",
                    evidence="proved by [probe #1]",
                    fix="fix 2",
                    repro_probes=[1],
                )
            ],
            summary="Found schema bug in [probe #1]",
        ),
        probes=[ProbeRecord(probe_id=1, code_sha256="s2", rc=0)],
        actions=[{"probe_id": 1, "output": "[probe #1] rc=0"}],
    )
    merged_vis = merge_audit_results(
        [("grading_security", s1), ("alignment_flakiness", s2)],
        prior_findings=[vis_prior],
        reserved_finding_ids={vis_prior.id},
    )
    assert [f.id for f in merged_vis.output.findings] == ["AUD-02", "AUD-03"]
    assert merged_vis.actions[1]["probe_id"] == 2
    assert merged_vis.actions[1]["output"] == "[probe #2] rc=0"
    assert "[probe #2]" in merged_vis.output.summary

    # 10. Assessor duplicate verdict consolidates probes and removes duplicate cleanly
    from cua_verifier.qa.agents import apply_audit_assessment

    deduped = apply_audit_assessment(
        merged_vis.output,
        AuditAssessment(
            items=[
                AuditAssessmentItem(
                    finding_id="AUD-02", verdict="keep", reason="primary root cause"
                ),
                AuditAssessmentItem(
                    finding_id="AUD-03",
                    verdict="duplicate",
                    duplicate_of="AUD-02",
                    reason="same root cause",
                ),
            ]
        ),
    )
    assert [f.id for f in deduped.findings] == ["AUD-02"]
    assert deduped.findings[0].repro_probes == [1, 2]

    # 11. Increasing concurrency on a large verifier misses single-worker cache and runs 3 specialists
    big_task = tmp_path / "big-auto-task"
    (big_task / "tests").mkdir(parents=True)
    (big_task / "instruction.md").write_text("# Task\nDo big work\n")
    (big_task / "task.toml").write_text('[task]\nname = "big-auto"\n')
    (big_task / "tests" / "test_outputs.py").write_text(
        "# " + ("x" * 16_000) + "\ndef test_ok():\n    assert True\n"
    )
    rep_dir4 = tmp_path / "report-auto-scale"
    auto_calls: list[str | None] = []

    async def track_auto(
        _m: Any,
        _t: Path,
        _d: Path,
        ctx: dict[str, Any],
        _s: int,
        *,
        image: str | None = None,
    ) -> AuditResult:
        auto_calls.append(ctx.get("audit_focus"))
        return AuditResult(
            output=AuditOutput(findings=[], summary="clean"),
            probes=[ProbeRecord(probe_id=1, code_sha256="ok", rc=0)],
        )

    monkeypatch.setattr(rev_mod, "audit_verifier", track_auto)
    r_c1 = asyncio.run(
        rev_mod.run_qa(
            big_task, None, rep_dir4, model="test-model", audit_only=True, concurrency=1
        )
    )
    assert r_c1["audit_status"] == "PASS"
    assert auto_calls == [None]
    rev_mod.write_report(rep_dir4, r_c1)

    auto_calls.clear()
    r_c3 = asyncio.run(
        rev_mod.run_qa(
            big_task, None, rep_dir4, model="test-model", audit_only=True, concurrency=3
        )
    )
    assert r_c3["audit_status"] == "PASS"
    assert len(auto_calls) == 3

    # 12. Assessor LookupError sets assessment_pending instead of crashing orchestration
    async def lookup_err_assessor(*_args: Any, **_kwargs: Any) -> AuditOutput:
        raise LookupError("missing verdict key")

    monkeypatch.setattr(rev_mod, "audit_verifier", three_fresh_aud01)
    monkeypatch.setattr(rev_mod, "assess_audit_blockers", lookup_err_assessor)
    r_lkp = asyncio.run(
        rev_mod.run_qa(
            task,
            None,
            tmp_path / "report-assessor-lkp",
            model="test-model",
            audit_only=True,
            audit_workers=1,
        )
    )
    assert r_lkp["audit_status"] == "FAIL"

    # 13. Near-identical titles (latitude vs longitude) do NOT match, prior findings cannot be marked duplicate,
    #     and cached canonical duplicates (AUD-01 + aud-1) are rejected even without prior findings
    from cua_verifier.qa.models import audit_finding_matches_prior

    f_lat = Finding(
        id="AUD-01",
        stage="audit",
        severity="must_fix",
        area="grading",
        title="Verifier accepts invalid latitude values",
        evidence="p1",
        fix="f1",
        repro_probes=[1],
    )
    f_lon = f_lat.model_copy(
        update={"title": "Verifier accepts invalid longitude values", "status": "fixed"}
    )
    assert not audit_finding_matches_prior(f_lat, f_lon)

    with pytest.raises(ValueError, match="Prior finding"):
        apply_audit_assessment(
            merged_vis.output,
            AuditAssessment(
                items=[
                    AuditAssessmentItem(
                        finding_id="AUD-02",
                        verdict="duplicate",
                        duplicate_of="AUD-03",
                        reason="dup",
                    ),
                    AuditAssessmentItem(
                        finding_id="AUD-03", verdict="keep", reason="keep"
                    ),
                ]
            ),
            prior_finding_ids={"AUD-02"},
        )

    rep_dir5 = tmp_path / "report-canon-dup-cache"
    dup_calls = 0

    async def emit_canon_dups_once(
        _m: Any,
        _t: Path,
        _d: Path,
        ctx: dict[str, Any],
        _s: int,
        *,
        image: str | None = None,
    ) -> AuditResult:
        nonlocal dup_calls
        dup_calls += 1
        if dup_calls == 1:
            return AuditResult(
                output=AuditOutput(
                    findings=[
                        Finding(
                            id="AUD-01",
                            stage="audit",
                            severity="warning",
                            area="grading",
                            title="Warn A",
                            evidence="p1",
                            fix="f1",
                            repro_probes=[1],
                        ),
                        Finding(
                            id="aud-1",
                            stage="audit",
                            severity="warning",
                            area="grading",
                            title="Warn B",
                            evidence="p1",
                            fix="f2",
                            repro_probes=[1],
                        ),
                    ],
                    summary="dup",
                ),
                probes=[ProbeRecord(probe_id=1, code_sha256="d1", rc=0)],
            )
        return AuditResult(
            output=AuditOutput(findings=[], summary="clean"),
            probes=[ProbeRecord(probe_id=1, code_sha256="d2", rc=0)],
        )

    monkeypatch.setattr(rev_mod, "audit_verifier", emit_canon_dups_once)
    asyncio.run(
        rev_mod.run_qa(
            task, None, rep_dir5, model="test-model", audit_only=True, audit_workers=1
        )
    )
    # Second run (still no prior report written) must reject cached canonical duplicate and re-run
    r_clean = asyncio.run(
        rev_mod.run_qa(
            task, None, rep_dir5, model="test-model", audit_only=True, audit_workers=1
        )
    )
    assert dup_calls == 2
    assert r_clean["audit_status"] == "PASS"


def test_pr105_premerge_five_fixes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify the 5 pre-merge orchestration/cache/Modal fixes."""
    import threading
    import time

    from cua_verifier.qa import challenge as chal_mod
    from cua_verifier.qa import modal_backend as mb_mod
    from cua_verifier.qa import review as rev_mod
    from cua_verifier.qa.agents import apply_audit_assessment
    from cua_verifier.qa.models import (
        AuditAssessment,
        AuditAssessmentItem,
        AuditOutput,
        Challenges,
        CoverageOutput,
        CoverageResult,
        Finding,
        Variant,
        WorkflowItem,
    )
    from cua_verifier.schema import (
        Criterion,
        CriterionVerdict,
        CuaReport,
        Rubric,
        SessionSpec,
    )

    # 1. Audit downgrade of an unrelated defect sharing AUD-01 cannot clear prior AUD-01
    prior_aud1 = Finding(
        id="AUD-01",
        stage="audit",
        severity="must_fix",
        area="grading",
        title="Verifier ignores missing output file",
        evidence="probe 1",
        fix="check file exists",
        repro_probes=[1],
    )
    fresh_unrelated = Finding(
        id="AUD-01",
        stage="audit",
        severity="must_fix",
        area="grading",
        title="Verifier enforces exact banner punctuation",
        evidence="probe 2",
        fix="loosen text check",
        repro_probes=[1],
    )
    assessed = apply_audit_assessment(
        AuditOutput(findings=[fresh_unrelated], summary="audit"),
        AuditAssessment(
            items=[
                AuditAssessmentItem(
                    finding_id="AUD-01",
                    verdict="downgrade",
                    reason="nitpick",
                )
            ]
        ),
        prior_finding_ids={"AUD-01"},
        prior_findings=[prior_aud1],
    )
    assert assessed.findings[0].severity == "warning"
    assert assessed.findings[0].retest is None
    reconciled = rev_mod._reconcile_audit_findings(
        assessed.findings,
        [prior_aud1],
        prior_fingerprints={
            rev_mod.audit_id_key(prior_aud1.id): rev_mod.audit_finding_fingerprint(
                prior_aud1
            )
        },
    )
    merged = rev_mod._merge_findings([prior_aud1], reconciled)
    by_id = {f.id: f for f in merged}
    assert by_id["AUD-01"].status == "open"
    assert by_id["AUD-01"].severity == "must_fix"
    assert "AUD-02" in by_id and by_id["AUD-02"].severity == "warning"

    # 2. Coverage cache rejects unrelated fixed coverage/COV-01 when prior coverage/COV-01 differs
    task = _make_cli_task(tmp_path, "cov-identity-task")
    rep_dir = tmp_path / "cov-identity-rep"
    rep_dir.mkdir(parents=True)
    cov_calls = 0

    async def fake_cov_run(*_args: Any, **_kwargs: Any) -> CoverageResult:
        nonlocal cov_calls
        cov_calls += 1
        if cov_calls == 1:
            return CoverageResult(
                output=CoverageOutput(
                    workflows=[
                        WorkflowItem(
                            area="file",
                            workflow="Save",
                            priority="core",
                            status="tested_deterministic",
                            evidence="ok",
                        )
                    ],
                    findings=[
                        Finding(
                            id="coverage/COV-01",
                            stage="review",
                            severity="must_fix",
                            area="coverage",
                            title="Missing Save workflow",
                            evidence="save",
                            fix="add save",
                            status="fixed",
                            retest="verified save",
                        )
                    ],
                    summary="save fixed",
                )
            )
        return CoverageResult(
            output=CoverageOutput(
                workflows=[
                    WorkflowItem(
                        area="file",
                        workflow="Export",
                        priority="core",
                        status="tested_deterministic",
                        evidence="ok",
                    )
                ],
                findings=[
                    Finding(
                        id="coverage/COV-01",
                        stage="review",
                        severity="must_fix",
                        area="coverage",
                        title="Missing Export workflow",
                        evidence="export",
                        fix="add export",
                        status="fixed",
                        retest="verified export",
                    )
                ],
                summary="export fixed",
            )
        )

    monkeypatch.setattr(rev_mod, "discover_coverage", fake_cov_run)
    # Run 1 writes a cached coverage result that fixed "Missing Save workflow"
    asyncio.run(
        rev_mod.run_qa(task, None, rep_dir, model="m", review_only=True, run_all=True)
    )
    assert cov_calls == 1
    # Now inject an earlier report whose open coverage/COV-01 is "Missing Export workflow"
    prior_export_rep = {
        "task": task.name,
        "overall": "FAIL",
        "findings": [
            Finding(
                id="coverage/COV-01",
                stage="review",
                severity="must_fix",
                area="coverage",
                title="Missing Export workflow",
                evidence="export missing",
                fix="add export",
            ).model_dump()
        ],
    }
    rev_mod.write_report(rep_dir, prior_export_rep)
    r_cov2 = asyncio.run(
        rev_mod.run_qa(task, None, rep_dir, model="m", review_only=True, run_all=True)
    )
    assert cov_calls == 2
    assert r_cov2["review_status"] == "PASS"

    # 3. Timed-out Modal probe cannot execute late after timeout
    entered_fp = threading.Event()
    release_fp = threading.Event()
    executed_codes: list[str] = []

    class _DummySb:
        def terminate(self) -> None:
            pass

    monkeypatch.setattr(mb_mod, "_tar_task_bytes", lambda _p: b"tar")
    monkeypatch.setattr(
        mb_mod,
        "_start_sandbox_cancellable",
        lambda _fn: asyncio.sleep(0, result=_DummySb()),
    )
    monkeypatch.setattr(mb_mod, "_terminate_sandbox", lambda _sb: None)
    monkeypatch.setattr(mb_mod, "_stream_tar_into_sandbox", lambda *_a, **_k: None)

    fp_calls = 0

    def slow_then_fast_fp(_sb: Any) -> str:
        nonlocal fp_calls
        fp_calls += 1
        if fp_calls == 1:
            entered_fp.set()
            release_fp.wait(timeout=2.0)
        return "fp-1"

    def record_exec(_sb: Any, code: str, **_kw: Any) -> tuple[int, str, str]:
        executed_codes.append(code)
        return 0, "ok", ""

    monkeypatch.setattr(mb_mod, "_task_tree_fingerprint", slow_then_fast_fp)
    monkeypatch.setattr(mb_mod, "_exec_sync_python", record_exec)

    async def _run_modal_probe_race() -> None:
        # Patch _start_sandbox_cancellable to return _DummySb directly while keeping state["kernel_ro"]=False
        async def _fake_start(_fn: Any) -> Any:
            return _DummySb()

        monkeypatch.setattr(mb_mod, "_import_modal", lambda: object())
        monkeypatch.setattr(mb_mod, "_start_sandbox_cancellable", _fake_start)
        # Shrink asyncio.timeout in modal_backend by using timeout_s=-14 (timeout_s + 15 = 1s)
        async with mb_mod.modal_python_sandbox(task, "img-1") as exec_py:
            t1 = asyncio.create_task(
                exec_py("probe-1-should-not-run", probe_id=1, timeout_s=-14)
            )
            await asyncio.to_thread(entered_fp.wait, 2.0)
            rc1, _, err1 = await t1
            assert rc1 == 124 and "timed out" in err1
            release_fp.set()
            rc2, out2, _ = await exec_py("probe-2-runs", probe_id=2, timeout_s=5)
            assert rc2 == 0 and out2 == "ok"

    asyncio.run(_run_modal_probe_race())
    assert executed_codes == ["probe-2-runs"]

    # 4 & 5. Failed --fresh invalidates stale passing calibration cache, AND shared --fresh variants run once cleanly
    rubric = Rubric(
        sessions=[
            SessionSpec(
                id="s1",
                description="Do S1",
                criteria=[
                    Criterion(
                        id="c1",
                        description="Check C1",
                        type="binary",
                    ),
                    Criterion(
                        id="c2",
                        description="Check C2",
                        type="binary",
                    ),
                ],
            )
        ]
    )
    cal_root = tmp_path / "cal-root"
    cal_root.mkdir(parents=True)
    archive = tmp_path / "archive.tar"
    archive.write_bytes(b"tar")

    class _FakeDesktop:
        async def __aenter__(self) -> Any:
            return lambda _cmd, _lim=1000: asyncio.sleep(0, result=(0, b""))

        async def __aexit__(self, *_a: object) -> None:
            return None

    monkeypatch.setattr(chal_mod, "desktop", lambda *_a, **_k: _FakeDesktop())
    grade_calls = 0
    fail_grade = False

    async def fake_grade_variant(
        _exec: Any,
        session: SessionSpec,
        stage_dir: Path,
        *_args: Any,
        **_kwargs: Any,
    ) -> CuaReport:
        nonlocal grade_calls
        grade_calls += 1
        if fail_grade:
            raise TimeoutError("simulated timeout")
        rep = CuaReport(
            backend="mock",
            explorer_model="m",
            verdicts=[
                CriterionVerdict(
                    criterion_id="c1", status="pass", score=1.0, reason="pass"
                ),
                CriterionVerdict(
                    criterion_id="c2", status="pass", score=1.0, reason="pass"
                ),
            ],
            provenance={"rubric_sha256": Rubric(sessions=[session]).sha256},
        )
        (stage_dir / "reward-details.json").write_text(
            rep.model_dump_json(indent=2), encoding="utf-8"
        )
        return rep

    monkeypatch.setattr(chal_mod, "grade_variant", fake_grade_variant)

    plan_a = Challenges(
        setup="echo setup",
        cases=[
            Variant(
                case_id="a-work",
                criterion_id="c1",
                expected="pass",
                basis="working baseline",
                variant="echo work",
            ),
            Variant(
                case_id="a-bad",
                criterion_id="c1",
                expected="fail",
                basis="broken variant a",
                variant="echo bad-a",
            ),
        ],
    )
    plan_b = Challenges(
        setup="echo setup",
        cases=[
            Variant(
                case_id="b-work",
                criterion_id="c2",
                expected="pass",
                basis="working baseline",
                variant="echo work",
            ),
            Variant(
                case_id="b-bad",
                criterion_id="c2",
                expected="fail",
                basis="broken variant b",
                variant="echo bad-b",
            ),
        ],
    )
    locks: dict[Path, asyncio.Lock] = {}
    refreshed: set[Path] = set()

    # Initial --fresh across two plans sharing "echo work" executes "echo work" ONCE (total 3 runs, not 4)
    async def _run_both() -> tuple[list[Any], list[Any]]:
        return await asyncio.gather(
            chal_mod.exercise(
                plan_a,
                rubric,
                archive,
                "dig",
                "sha",
                "m",
                cal_root,
                time.monotonic() + 120,
                {},
                path_locks=locks,
                refreshed_paths=refreshed,
                fresh=True,
            ),
            chal_mod.exercise(
                plan_b,
                rubric,
                archive,
                "dig",
                "sha",
                "m",
                cal_root,
                time.monotonic() + 120,
                {},
                path_locks=locks,
                refreshed_paths=refreshed,
                fresh=True,
            ),
        )

    obs_a, obs_b = asyncio.run(_run_both())
    assert grade_calls == 3
    assert all(o.status == "pass" for o in (*obs_a, *obs_b))
    for o in (*obs_a, *obs_b):
        assert o.report is not None and (cal_root / o.report).exists()

    # Now a failed --fresh run must unlink stale cached PASS so an ordinary rerun does NOT resurrect PASS
    fail_grade = True
    obs_fail = asyncio.run(
        chal_mod.exercise(
            plan_a,
            rubric,
            archive,
            "dig",
            "sha",
            "m",
            cal_root,
            time.monotonic() + 120,
            {},
            fresh=True,
        )
    )
    assert all(o.status == "error" for o in obs_fail)
    calls_before_rerun = grade_calls
    fail_grade = False
    obs_rerun = asyncio.run(
        chal_mod.exercise(
            plan_a,
            rubric,
            archive,
            "dig",
            "sha",
            "m",
            cal_root,
            time.monotonic() + 120,
            {},
            fresh=False,
        )
    )
    assert grade_calls == calls_before_rerun + 2
    assert all(o.status == "pass" for o in obs_rerun)


def test_full_check_skips_calibration_when_audit_or_review_fails_and_blocks_false_dispute_pass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Skip expensive live calibration when audit/review fail, never allow false PASS via dispute, and honor --run-all."""
    from cua_verifier.qa import review as rev_mod
    from cua_verifier.qa.models import (
        AuditOutput,
        AuditResult,
        Challenges,
        CoverageOutput,
        CoverageResult,
        Dispute,
        Effect,
        Finding,
        Observation,
        ProbeRecord,
        SessionOutput,
        SessionResult,
        Variant,
        WorkflowItem,
    )
    from cua_verifier.schema import Criterion, Rubric, SessionSpec

    task = tmp_path / "cua-gate-skip-task"
    (task / "tests" / "cua" / "sessions").mkdir(parents=True)
    (task / "tests" / "verifier").mkdir(parents=True)
    (task / "instruction.md").write_text("# Task\nDo the workflow.\n", encoding="utf-8")
    (task / "task.toml").write_text(
        "[task]\nname = 'cua-gate-skip-task'\n", encoding="utf-8"
    )
    (task / "tests" / "test.sh").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    (task / "tests" / "verifier" / "grade.py").write_text(
        "def grade(x):\n    return 1.0 if x else 0.0\n", encoding="utf-8"
    )
    (task / "tests" / "cua" / "sessions" / "s1.toml").write_text(
        'id = "s1"\ndescription = "Session 1"\n[[criteria]]\nid = "c1"\ndescription = "Check c1"\ntype = "binary"\n',
        encoding="utf-8",
    )
    rubric = Rubric(
        sessions=[
            SessionSpec(
                id="s1",
                description="Session 1",
                criteria=[Criterion(id="c1", description="Check c1", type="binary")],
            )
        ]
    )

    monkeypatch.setattr(
        rev_mod,
        "run_preflight",
        lambda *_a, **_k: (
            PreflightResult(
                status="PASS",
                checks=[PreflightCheck(name="cua_lint", status="PASS", detail="ok")],
            ),
            rubric,
            None,
        ),
    )
    monkeypatch.setattr(rev_mod, "ensure_desktop_image", lambda *_a, **_k: "sha256:img")
    monkeypatch.setattr(
        rev_mod,
        "write_snapshot",
        lambda _t, p: (p.write_bytes(b"tar"), p)[1],
    )

    audit_fails = True
    review_fails = False
    cov_calls = 0
    session_calls = 0
    cal_calls = 0

    async def fake_audit(*_a: Any, **_k: Any) -> AuditResult:
        findings = (
            [
                Finding(
                    id="AUD-01",
                    stage="audit",
                    severity="must_fix",
                    area="grading",
                    title="Real verifier bug",
                    evidence="probe #1",
                    fix="fix it",
                    repro_probes=[1],
                )
            ]
            if audit_fails
            else []
        )
        return AuditResult(
            output=AuditOutput(findings=findings, summary="audit"),
            probes=[ProbeRecord(probe_id=1, code_sha256="a", rc=0)],
        )

    async def fake_assessor(
        _m: Any, _t: Path, _d: Path, out: AuditOutput, _s: int, **_k: Any
    ) -> AuditOutput:
        return out

    async def fake_cov(*_a: Any, **_k: Any) -> CoverageResult:
        nonlocal cov_calls
        cov_calls += 1
        findings = (
            [
                Finding(
                    id="coverage/COV-01",
                    stage="review",
                    severity="must_fix",
                    area="coverage",
                    title="Missing core workflow",
                    evidence="not covered",
                    fix="add check",
                )
            ]
            if review_fails
            else []
        )
        return CoverageResult(
            output=CoverageOutput(
                workflows=[
                    WorkflowItem(
                        area="ui",
                        workflow="Core flow",
                        priority="core",
                        status="tested_cua",
                        evidence="ok",
                    )
                ],
                findings=findings,
                summary="ok",
            )
        )

    plan = Challenges(
        setup="echo setup",
        cases=[
            Variant(
                case_id="w1",
                criterion_id="c1",
                expected="pass",
                basis="ok",
                variant="echo ok",
            ),
            Variant(
                case_id="b1",
                criterion_id="c1",
                expected="fail",
                basis="bad",
                variant="echo bad",
            ),
        ],
    )

    async def fake_session(
        _m: Any,
        _ses: SessionSpec,
        _arch: Path,
        _dig: str,
        s_dir: Path,
        *_a: Any,
        **_k: Any,
    ) -> SessionResult:
        nonlocal session_calls
        session_calls += 1
        s_dir.mkdir(parents=True, exist_ok=True)
        png = b"\x89PNG\r\n\x1a\n" + b"0" * 16
        import hashlib

        sha = hashlib.sha256(png).hexdigest()
        (s_dir / f"{sha}.png").write_bytes(png)
        return SessionResult(
            session_id="s1",
            output=SessionOutput(
                effects=[
                    Effect(criterion_id="c1", frame=1, observed="ok", complete=True)
                ],
                findings=[],
                notes="ok",
            ),
            actions=[{"frame": 1, "file": f"{sha}.png", "sha256": sha}],
            challenges=[plan],
        )

    async def fake_exercise(*_a: Any, **_k: Any) -> list[Observation]:
        nonlocal cal_calls
        cal_calls += 1
        return [
            Observation(
                case_id="w1",
                criterion_id="c1",
                expected="pass",
                basis="ok",
                kind="run",
                status="pass",
            ),
            Observation(
                case_id="b1",
                criterion_id="c1",
                expected="fail",
                basis="bad",
                kind="run",
                status="fail",
            ),
        ]

    monkeypatch.setattr(rev_mod, "audit_verifier", fake_audit)
    monkeypatch.setattr(rev_mod, "assess_audit_blockers", fake_assessor)
    monkeypatch.setattr(rev_mod, "discover_coverage", fake_cov)
    monkeypatch.setattr(rev_mod, "visit_session", fake_session)
    monkeypatch.setattr(rev_mod, "exercise", fake_exercise)

    rep_dir = tmp_path / "rep"
    # 1. Default full check with failing Audit skips BOTH Review (coverage + desktop sessions) AND Calibration
    r1 = asyncio.run(
        rev_mod.run_qa(task, rubric, rep_dir, model="m", image="img", audit_workers=1)
    )
    assert r1["audit_status"] == "FAIL"
    assert r1["review_status"] == "SKIPPED"
    assert r1["skip_reasons"]["review"] == "audit failed"
    assert r1["calibration_status"] == "SKIPPED"
    assert r1["skip_reasons"]["calibration"] == "audit failed"
    assert r1["overall"] == "FAIL"
    assert cov_calls == 0
    assert session_calls == 0
    assert cal_calls == 0

    # 2. Disputing AUD-01 on that report must NOT yield a false PASS while Review & Calibration are SKIPPED
    aud1 = next(f for f in r1["findings"] if f["id"] == "AUD-01")
    disputed = rev_mod.apply_disputes(
        r1,
        {
            "AUD-01": Dispute(
                finding_id="AUD-01",
                task=task.name,
                title=aud1["title"],
                stage="audit",
                reason="waived",
                created_at="2026-12-31T00:00:00Z",
            )
        },
    )
    assert disputed["audit_status"] == "PASS"
    assert disputed["review_status"] == "SKIPPED"
    assert disputed["skip_reasons"]["review"] == "pending rerun after dispute"
    assert disputed["calibration_status"] == "SKIPPED"
    assert disputed["skip_reasons"]["calibration"] == "pending rerun after dispute"
    assert disputed["overall"] == "INCOMPLETE"
    from cua_verifier.qa.report import render

    disputed_md = render(disputed, markdown=True)
    assert (
        "Audit passed. Rerun the same check to execute review and calibration."
        in disputed_md
    )
    assert "Ready for live trials" not in disputed_md

    withdrawn = rev_mod.apply_disputes(disputed, {})
    assert withdrawn["audit_status"] == "FAIL"
    assert withdrawn["overall"] == "FAIL"
    assert withdrawn["skip_reasons"]["review"] == "audit failed"
    assert withdrawn["skip_reasons"]["calibration"] == "audit failed"

    # 3. --run-all forces BOTH Review and Calibration even when Audit fails
    r_all = asyncio.run(
        rev_mod.run_qa(
            task, rubric, rep_dir, model="m", image="img", audit_workers=1, run_all=True
        )
    )
    assert r_all["audit_status"] == "FAIL"
    assert r_all["review_status"] == "PASS"
    assert r_all["calibration_status"] == "PASS"
    assert r_all["overall"] == "FAIL"
    assert cov_calls == 1
    assert session_calls == 1
    assert cal_calls == 1
    assert "s1" in r_all["proposed_challenges"]

    # 3b. Combining --cases and --challenges must NOT bypass the calibration gate when Audit fails
    cases_file = tmp_path / "controls.jsonl"
    cases_file.write_text("", encoding="utf-8")
    challenges_file = tmp_path / "challenges.json"
    challenges_file.write_text(plan.model_dump_json(), encoding="utf-8")
    monkeypatch.setattr(rev_mod, "read_controls", lambda *_a, **_k: [])

    r_cases_chal = asyncio.run(
        rev_mod.run_qa(
            task,
            rubric,
            tmp_path / "rep-cases-chal",
            model="m",
            image="img",
            cases=cases_file,
            challenges_path=challenges_file,
            audit_workers=1,
        )
    )
    assert r_cases_chal["audit_status"] == "FAIL"
    assert r_cases_chal["review_status"] == "SKIPPED"
    assert r_cases_chal["calibration_status"] == "SKIPPED"
    assert r_cases_chal["skip_reasons"]["calibration"] == "audit failed"
    assert cal_calls == 1

    r_cases_chal_all = asyncio.run(
        rev_mod.run_qa(
            task,
            rubric,
            tmp_path / "rep-cases-chal-all",
            model="m",
            image="img",
            cases=cases_file,
            challenges_path=challenges_file,
            audit_workers=1,
            run_all=True,
        )
    )
    assert r_cases_chal_all["audit_status"] == "FAIL"
    assert r_cases_chal_all["review_status"] == "PASS"
    assert r_cases_chal_all["calibration_status"] == "PASS"
    assert cal_calls == 2

    # 3c. Static full CUA run (no --reference-image) with Audit disputed recommends --reference-image / --review-only
    r_static_full = asyncio.run(
        rev_mod.run_qa(
            task,
            rubric,
            tmp_path / "rep-static-full",
            model="m",
            image=None,
            audit_workers=1,
        )
    )
    assert r_static_full["audit_status"] == "FAIL"
    assert r_static_full["review_status"] == "SKIPPED"
    disputed_static = rev_mod.apply_disputes(
        r_static_full,
        {
            "AUD-01": Dispute(
                finding_id="AUD-01",
                task=task.name,
                title=aud1["title"],
                stage="audit",
                reason="waived",
                created_at="2026-12-31T00:00:00Z",
            )
        },
    )
    assert disputed_static["overall"] == "INCOMPLETE"
    assert disputed_static["error"] == rev_mod.DESKTOP_REQUIRED_ERROR
    disputed_static_md = render(disputed_static, markdown=True)
    assert (
        "Audit passed. Rerun with --reference-image to execute desktop review and calibration, or --review-only for static review."
        in disputed_static_md
    )
    assert (
        "Audit passed. Rerun the same check to execute review and calibration."
        not in disputed_static_md
    )

    # 4. Passing Audit + failing Review skips Calibration and blocks false PASS via review dispute
    audit_fails = False
    review_fails = True
    r_rev_fail = asyncio.run(
        rev_mod.run_qa(
            task, rubric, rep_dir, model="m", image="img", audit_workers=1, fresh=True
        )
    )
    assert r_rev_fail["audit_status"] == "PASS"
    assert r_rev_fail["review_status"] == "FAIL"
    assert r_rev_fail["calibration_status"] == "SKIPPED"
    assert r_rev_fail["skip_reasons"]["calibration"] == "review failed"
    assert r_rev_fail["overall"] == "FAIL"
    assert cal_calls == 2

    cov1 = next(f for f in r_rev_fail["findings"] if f["id"] == "coverage/COV-01")
    disputed_cov = rev_mod.apply_disputes(
        r_rev_fail,
        {
            "coverage/COV-01": Dispute(
                finding_id="coverage/COV-01",
                task=task.name,
                title=cov1["title"],
                stage="review",
                reason="waived",
                created_at="2026-12-31T00:00:00Z",
            )
        },
    )
    assert disputed_cov["review_status"] == "PASS"
    assert disputed_cov["calibration_status"] == "SKIPPED"
    assert disputed_cov["skip_reasons"]["calibration"] == "pending rerun after dispute"
    assert disputed_cov["overall"] == "INCOMPLETE"
    assert "Rerun the same check to execute calibration." in render(
        disputed_cov, markdown=True
    )

    # 5. Once Audit and Review both pass, default full check runs Calibration and returns OVERALL PASS
    review_fails = False
    r_pass = asyncio.run(
        rev_mod.run_qa(
            task, rubric, rep_dir, model="m", image="img", audit_workers=1, fresh=True
        )
    )
    assert r_pass["audit_status"] == "PASS"
    assert r_pass["review_status"] == "PASS"
    assert r_pass["calibration_status"] == "PASS"
    assert r_pass["overall"] == "PASS"
    assert cal_calls == 3


def test_audit_first_gating_edge_cases(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify audit-incomplete gating, --review-only gating, CUA-only bypass, and prior review finding separation."""
    from cua_verifier.qa import review as rev_mod
    from cua_verifier.qa.models import (
        AuditOutput,
        AuditResult,
        CoverageOutput,
        CoverageResult,
        Dispute,
        Effect,
        Finding,
        ProbeRecord,
        SessionOutput,
        SessionResult,
        WorkflowItem,
    )
    from cua_verifier.qa.report import render
    from cua_verifier.schema import Criterion, Rubric, SessionSpec

    # 1. Audit INCOMPLETE skips Review with skip_reasons["review"] == "audit incomplete"
    cli_task = _make_cli_task(tmp_path, "audit-inc-task")
    _stub_passing_preflight(monkeypatch)
    cov_calls = 0

    async def zero_probe_audit(*_a: Any, **_k: Any) -> AuditResult:
        return AuditResult(
            output=AuditOutput(summary="no probes", findings=[]), probes=[]
        )

    async def fake_cov(*_a: Any, **_k: Any) -> CoverageResult:
        nonlocal cov_calls
        cov_calls += 1
        return _cli_cov()

    monkeypatch.setattr(rev_mod, "audit_verifier", zero_probe_audit)
    monkeypatch.setattr(rev_mod, "discover_coverage", fake_cov)

    rep_inc = asyncio.run(
        rev_mod.run_qa(
            cli_task, None, tmp_path / "rep-inc", model="m", review_only=True
        )
    )
    assert rep_inc["audit_status"] == "INCOMPLETE"
    assert rep_inc["review_status"] == "SKIPPED"
    assert rep_inc["skip_reasons"]["review"] == "audit incomplete"
    assert rep_inc["overall"] == "INCOMPLETE"
    assert cov_calls == 0

    # 2. --review-only with failing Audit skips Review, and disputing Audit does NOT produce false PASS
    async def fail_audit(*_a: Any, **_k: Any) -> AuditResult:
        return AuditResult(
            output=AuditOutput(
                summary="failed",
                findings=[
                    Finding(
                        id="AUD-01",
                        stage="audit",
                        severity="must_fix",
                        area="grading",
                        title="Broken check",
                        evidence="probe #1",
                        fix="fix",
                        repro_probes=[1],
                    )
                ],
            ),
            probes=[ProbeRecord(probe_id=1, code_sha256="a", rc=0)],
        )

    async def passthrough_assessor(
        _m: Any, _t: Path, _d: Path, out: AuditOutput, _s: int, **_k: Any
    ) -> AuditOutput:
        return out

    monkeypatch.setattr(rev_mod, "audit_verifier", fail_audit)
    monkeypatch.setattr(rev_mod, "assess_audit_blockers", passthrough_assessor)

    rep_ro_dir = tmp_path / "rep-ro"
    # Seed a carried-over prior review must_fix to confirm it stays separated when Review is skipped
    rev_mod.write_report(
        rep_ro_dir,
        {
            "task": cli_task.name,
            "revision": "old",
            "overall": "FAIL",
            "findings": [
                Finding(
                    id="coverage/OLD-1",
                    stage="review",
                    severity="must_fix",
                    area="coverage",
                    title="Earlier review gap",
                    evidence="old",
                    fix="old fix",
                ).model_dump()
            ],
        },
    )
    rep_ro = asyncio.run(
        rev_mod.run_qa(
            cli_task, None, rep_ro_dir, model="m", review_only=True, audit_workers=1
        )
    )
    assert rep_ro["audit_status"] == "FAIL"
    assert rep_ro["review_status"] == "SKIPPED"
    assert rep_ro["skip_reasons"]["review"] == "audit failed"
    assert cov_calls == 0
    ro_md = render(rep_ro, markdown=True)
    assert "1 prior open review must_fix" in ro_md
    assert "Prior open review findings (review skipped: audit failed)" in ro_md

    aud1 = next(f for f in rep_ro["findings"] if f["id"] == "AUD-01")
    disputed_ro = rev_mod.apply_disputes(
        rep_ro,
        {
            "AUD-01": Dispute(
                finding_id="AUD-01",
                task=cli_task.name,
                title=aud1["title"],
                stage="audit",
                reason="waived",
                created_at="2026-12-31T00:00:00Z",
            )
        },
    )
    assert disputed_ro["audit_status"] == "PASS"
    assert disputed_ro["review_status"] == "SKIPPED"
    assert disputed_ro["skip_reasons"]["review"] == "pending rerun after dispute"
    assert disputed_ro["overall"] == "INCOMPLETE"
    assert "Audit passed. Rerun the same check to execute review." in render(
        disputed_ro, markdown=True
    )

    # 3. CUA-only task with NO deterministic verifier code (audit SKIPPED) runs Review immediately
    cua_only = tmp_path / "cua-only-task"
    (cua_only / "tests" / "cua" / "sessions").mkdir(parents=True)
    (cua_only / "instruction.md").write_text("# CUA-only task\n", encoding="utf-8")
    (cua_only / "task.toml").write_text(
        "[task]\nname = 'cua-only-task'\n", encoding="utf-8"
    )
    (cua_only / "tests" / "cua" / "sessions" / "s1.toml").write_text(
        'id = "s1"\ndescription = "Session 1"\n[[criteria]]\nid = "c1"\ndescription = "Check c1"\ntype = "binary"\n',
        encoding="utf-8",
    )
    rubric = Rubric(
        sessions=[
            SessionSpec(
                id="s1",
                description="Session 1",
                criteria=[Criterion(id="c1", description="Check c1", type="binary")],
            )
        ]
    )
    session_calls = 0

    async def fake_session(
        _m: Any,
        _ses: SessionSpec,
        _arch: Path,
        _dig: str,
        s_dir: Path,
        *_a: Any,
        **_k: Any,
    ) -> SessionResult:
        nonlocal session_calls
        session_calls += 1
        s_dir.mkdir(parents=True, exist_ok=True)
        png = b"\x89PNG\r\n\x1a\n" + b"0" * 16
        sha = hashlib.sha256(png).hexdigest()
        (s_dir / f"{sha}.png").write_bytes(png)
        return SessionResult(
            session_id="s1",
            output=SessionOutput(
                effects=[
                    Effect(criterion_id="c1", frame=1, observed="ok", complete=True)
                ],
                findings=[],
                notes="ok",
            ),
            actions=[{"frame": 1, "file": f"{sha}.png", "sha256": sha}],
        )

    monkeypatch.setattr(
        rev_mod,
        "run_preflight",
        lambda *_a, **_k: (
            PreflightResult(
                status="PASS",
                checks=[PreflightCheck(name="cua_lint", status="PASS", detail="ok")],
            ),
            rubric,
            None,
        ),
    )
    monkeypatch.setattr(rev_mod, "ensure_desktop_image", lambda *_a, **_k: "sha256:img")
    monkeypatch.setattr(
        rev_mod, "write_snapshot", lambda _t, p: (p.write_bytes(b"tar"), p)[1]
    )
    monkeypatch.setattr(rev_mod, "visit_session", fake_session)
    monkeypatch.setattr(
        rev_mod,
        "discover_coverage",
        lambda *_a, **_k: asyncio.sleep(
            0,
            result=CoverageResult(
                output=CoverageOutput(
                    workflows=[
                        WorkflowItem(
                            area="ui",
                            workflow="Flow",
                            priority="core",
                            status="tested_cua",
                            evidence="ok",
                        )
                    ],
                    findings=[],
                    summary="ok",
                )
            ),
        ),
    )

    rep_cua_only = asyncio.run(
        rev_mod.run_qa(
            cua_only,
            rubric,
            tmp_path / "rep-cua-only",
            model="m",
            image="img",
            review_only=True,
        )
    )
    assert rep_cua_only["audit_status"] == "SKIPPED"
    assert rep_cua_only["review_status"] == "PASS"
    assert session_calls == 1

    # 4. Blocked report with skipped stages must never claim Audit passed or overwrite skip_reasons
    blocked_report = {
        "task": "blocked-task",
        "task_kind": "cua",
        "mode": "full",
        "revision": "blocked",
        "overall": "INCOMPLETE",
        "preflight_status": "SKIPPED",
        "audit_status": "SKIPPED",
        "review_status": "SKIPPED",
        "calibration_status": "SKIPPED",
        "skip_reasons": {
            "preflight": "invalid --params",
            "audit": "invalid --params",
            "review": "invalid --params",
            "calibration": "invalid --params",
        },
        "error": "Invalid --params JSON",
        "findings": [],
    }
    blocked_md = render(blocked_report, markdown=True)
    assert "Audit passed" not in blocked_md
    assert "Next step" not in blocked_md
    recomputed_blocked = rev_mod.apply_disputes(blocked_report, {})
    assert recomputed_blocked["overall"] == "INCOMPLETE"
    assert recomputed_blocked["skip_reasons"]["review"] == "invalid --params"


def test_prior_warnings_do_not_force_retests_or_bust_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Carried-over non-blocking warnings must not be handed to workers for retesting or bust Audit/Coverage caches."""
    import cua_verifier.qa.review as rev_mod
    from cua_verifier.qa.models import (
        AuditOutput,
        AuditResult,
        CoverageOutput,
        CoverageResult,
        Finding,
        ProbeRecord,
        WorkflowItem,
    )

    task = _make_cli_task(tmp_path, "warn-cache-task")
    _stub_passing_preflight(monkeypatch)
    rep_dir = tmp_path / "rep"
    rep_dir.mkdir()
    prior_report = {
        "task": task.name,
        "task_kind": "cli",
        "mode": "full",
        "revision": "old",
        "overall": "PASS",
        "preflight_status": "PASS",
        "audit_status": "PASS",
        "review_status": "PASS",
        "calibration_status": "SKIPPED",
        "findings": [
            Finding(
                id="AUD-01",
                stage="audit",
                severity="warning",
                area="grading",
                title="Minor audit warning",
                evidence="probe [probe #1]",
                fix="optional",
                repro_probes=[1],
            ).model_dump(),
            Finding(
                id="coverage/COV-01",
                stage="review",
                severity="warning",
                area="coverage",
                title="Minor coverage warning",
                evidence="checked",
                fix="optional",
            ).model_dump(),
        ],
    }
    (rep_dir / "report.json").write_text(json.dumps(prior_report), encoding="utf-8")

    audit_calls = 0
    cov_calls = 0
    seen_audit_prior: list[list[dict[str, Any]]] = []
    seen_cov_prior: list[list[dict[str, Any]]] = []
    seen_assessor_warnings: list[list[str]] = []

    async def fake_audit(
        _m: Any, _t: Path, _d: Path, ctx: dict[str, Any], _s: int, **_kw: Any
    ) -> AuditResult:
        nonlocal audit_calls
        audit_calls += 1
        seen_audit_prior.append(list(ctx.get("prior_findings") or []))
        return AuditResult(
            output=AuditOutput(
                findings=[
                    Finding(
                        id="AUD-02",
                        stage="audit",
                        severity="must_fix",
                        area="grading",
                        title="Minor audit warning",
                        evidence="probe [probe #1]",
                        fix="optional",
                        repro_probes=[1],
                    )
                ],
                summary="re-raised warning",
            ),
            probes=[ProbeRecord(probe_id=1, code_sha256="sha1", rc=0)],
        )

    async def fake_assess(
        _m: Any,
        _t: Path,
        _d: Path,
        out: AuditOutput,
        _s: int,
        *,
        prior_warnings: Any = (),
        **_kw: Any,
    ) -> AuditOutput:
        seen_assessor_warnings.append([w.id for w in prior_warnings])
        return AuditOutput(
            findings=[
                f.model_copy(update={"severity": "warning"}) for f in out.findings
            ],
            summary=out.summary,
        )

    async def fake_cov(
        _m: Any, _t: Path, _d: Path, ctx: dict[str, Any], _s: int, **_kw: Any
    ) -> CoverageResult:
        nonlocal cov_calls
        cov_calls += 1
        seen_cov_prior.append(list(ctx.get("previous_findings") or []))
        return CoverageResult(
            output=CoverageOutput(
                workflows=[
                    WorkflowItem(
                        area="cli",
                        workflow="CLI flow",
                        priority="core",
                        status="tested_deterministic",
                        evidence="tests/verify.py",
                    )
                ],
                findings=[],
                summary="clean",
            )
        )

    monkeypatch.setattr(rev_mod, "audit_verifier", fake_audit)
    monkeypatch.setattr(rev_mod, "assess_audit_blockers", fake_assess)
    monkeypatch.setattr(rev_mod, "discover_coverage", fake_cov)

    rep1 = asyncio.run(
        rev_mod.run_qa(task, None, rep_dir, model="test-model", audit_workers=1)
    )
    assert rep1["overall"] == "PASS"
    assert audit_calls == 1
    assert cov_calls == 1
    assert seen_audit_prior == [[]]
    assert seen_cov_prior == [[]]
    assert seen_assessor_warnings == [["AUD-01"]]

    # Re-running with prior report containing AUD-02 warning must hit both caches cleanly.
    rep2 = asyncio.run(
        rev_mod.run_qa(task, None, rep_dir, model="test-model", audit_workers=1)
    )
    assert rep2["overall"] == "PASS"
    assert audit_calls == 1
    assert cov_calls == 1


def test_assess_audit_blockers_prior_warning_id_collision_uses_identity(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """When prior_warnings records are provided, an unrelated new blocker reusing a prior warning ID
    must NOT be tagged was_prior_warning=True (ID-only fallback applies only when prior_warnings is empty).
    """
    from cua_verifier.qa import agents as agents_mod
    from cua_verifier.qa.models import AuditAssessment, AuditAssessmentItem

    seen_prompts: list[dict[str, Any]] = []

    class _FakeRunResult:
        def __init__(self, out: AuditAssessment) -> None:
            self.output = out

    class _FakeAgent:
        def __init__(self, *_a: Any, **_kw: Any) -> None:
            self._validator: Any = None

        def output_validator(self, fn: Any) -> Any:
            self._validator = fn
            return fn

        async def run(self, prompt: str, **_kw: Any) -> _FakeRunResult:
            payload = json.loads(prompt)
            seen_prompts.append(payload)
            out = AuditAssessment(
                items=[
                    AuditAssessmentItem(
                        finding_id=c["finding_id"],
                        verdict="keep",
                        reason="real blocker",
                    )
                    for c in payload["candidates"]
                ]
            )
            if self._validator is not None:
                out = self._validator(out)
            return _FakeRunResult(out)

    monkeypatch.setattr(agents_mod, "_build_agent", lambda *_a, **_kw: _FakeAgent())

    prior_warn = Finding(
        id="AUD-01",
        stage="audit",
        severity="warning",
        area="grading",
        title="Minor rounding warning",
        evidence="probe [probe #1]",
        fix="optional",
        repro_probes=[1],
    )
    unrelated_new = Finding(
        id="AUD-01",
        stage="audit",
        severity="must_fix",
        area="isolation",
        title="Verifier leaks reference solution into workspace",
        evidence="probe [probe #1]",
        fix="remove leak",
        repro_probes=[1],
    )
    same_warn = Finding(
        id="AUD-02",
        stage="audit",
        severity="must_fix",
        area="grading",
        title="Minor rounding warning",
        evidence="probe [probe #2]",
        fix="optional",
        repro_probes=[2],
    )

    # With prior_warnings supplied: unrelated AUD-01 is False, matching AUD-02 is True.
    asyncio.run(
        agents_mod.assess_audit_blockers(
            "test-model",
            tmp_path,
            tmp_path / "run1",
            AuditOutput(findings=[unrelated_new, same_warn], summary="check"),
            60,
            prior_warning_ids={"AUD-01"},
            prior_warnings=[prior_warn],
        )
    )
    cands1 = {
        c["finding_id"]: c["was_prior_warning"] for c in seen_prompts[-1]["candidates"]
    }
    assert cands1 == {"AUD-01": False, "AUD-02": True}

    # Without prior_warnings records: falls back to prior_warning_ids matching.
    asyncio.run(
        agents_mod.assess_audit_blockers(
            "test-model",
            tmp_path,
            tmp_path / "run2",
            AuditOutput(findings=[unrelated_new], summary="check"),
            60,
            prior_warning_ids={"AUD-01"},
        )
    )
    cands2 = {
        c["finding_id"]: c["was_prior_warning"] for c in seen_prompts[-1]["candidates"]
    }
    assert cands2 == {"AUD-01": True}


def test_retested_audit_downgrade_preserves_retest_and_reconciles_cache(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """Downgrading a retested prior audit finding must preserve its retest text,
    reconcile onto the prior AUD-ID (no stuck must_fix or duplicate AUD-02), and keep cache valid.
    """
    from cua_verifier.qa import review as rev_mod
    from cua_verifier.qa.agents import apply_audit_assessment, apply_coverage_assessment
    from cua_verifier.qa.models import (
        AuditAssessment,
        AuditAssessmentItem,
        AuditOutput,
        AuditResult,
        CoverageAssessment,
        CoverageAssessmentItem,
        CoverageOutput,
        Finding,
        ProbeRecord,
        WorkflowItem,
    )

    prior_aud1 = Finding(
        id="AUD-01",
        stage="audit",
        severity="must_fix",
        area="grading",
        title="Verifier checks exact formatting",
        evidence="probe [probe #1]",
        fix="allow equivalent formatting",
        repro_probes=[1],
    )
    retested_aud1 = Finding(
        id="AUD-01",
        stage="audit",
        severity="must_fix",
        area="grading",
        title="Verifier enforces strict whitespace formatting",
        evidence="rechecked [probe #1]",
        fix="allow equivalent whitespace",
        retest="Re-ran probe #1; reproduces only on extra whitespace",
        repro_probes=[1],
    )

    # 1. Unit check: apply_audit_assessment preserves existing retest text and reconciles to AUD-01.
    assessed = apply_audit_assessment(
        AuditOutput(findings=[retested_aud1], summary="retest"),
        AuditAssessment(
            items=[
                AuditAssessmentItem(
                    finding_id="AUD-01",
                    verdict="downgrade",
                    reason="non-material formatting edge case",
                )
            ]
        ),
        prior_finding_ids={"AUD-01"},
        prior_findings=[prior_aud1],
    )
    assert len(assessed.findings) == 1
    downgraded = assessed.findings[0]
    assert downgraded.severity == "warning"
    assert downgraded.retest is not None
    assert downgraded.retest.startswith(
        "Re-ran probe #1; reproduces only on extra whitespace"
    )
    assert "Assessor downgraded to warning:" in downgraded.retest

    prior_fps = {
        rev_mod.audit_id_key(prior_aud1.id): rev_mod.audit_finding_fingerprint(
            prior_aud1
        )
    }
    reconciled = rev_mod._reconcile_audit_findings(
        assessed.findings, [prior_aud1], prior_fingerprints=prior_fps
    )
    merged = rev_mod._merge_findings([prior_aud1], reconciled)
    assert [f.id for f in merged] == ["AUD-01"]
    assert merged[0].severity == "warning"

    # 2. Coverage assessor downgrade also preserves existing retest text on prior findings.
    prior_cov = Finding(
        id="coverage/COV-01",
        stage="review",
        severity="must_fix",
        area="coverage",
        title="Missing secondary shortcut check",
        evidence="review",
        fix="add check",
    )
    retested_cov = prior_cov.model_copy(
        update={"retest": "Rechecked after patch; shortcut still untested"}
    )
    cov_assessed = apply_coverage_assessment(
        CoverageOutput(
            workflows=[
                WorkflowItem(
                    area="ui",
                    workflow="Secondary shortcut",
                    priority="core",
                    status="missing",
                    finding_id="coverage/COV-01",
                    evidence="not covered",
                )
            ],
            findings=[retested_cov],
            summary="cov",
        ),
        CoverageAssessment(
            items=[
                CoverageAssessmentItem(
                    area="ui",
                    workflow="Secondary shortcut",
                    verdict="secondary",
                    evidence="optional convenience feature",
                )
            ]
        ),
        prior_finding_ids={"coverage/COV-01"},
        prior_findings=[prior_cov],
    )
    assert cov_assessed.findings[0].severity == "warning"
    assert cov_assessed.findings[0].retest is not None
    assert cov_assessed.findings[0].retest.startswith(
        "Rechecked after patch; shortcut still untested"
    )
    assert "Assessor downgraded to secondary:" in cov_assessed.findings[0].retest

    # 3. End-to-end run_qa: retest downgrade passes audit without duplicate AUD-02 and hits cache.
    task = _make_cli_task(tmp_path, "retest-downgrade-task")
    rep_dir = tmp_path / "retest-downgrade-rep"
    rep_dir.mkdir(parents=True)
    seed_report = {
        "task": task.name,
        "findings": [prior_aud1.model_dump()],
    }
    (rep_dir / "report.json").write_text(json.dumps(seed_report), encoding="utf-8")

    audit_calls = 0

    async def fake_audit(
        _m: Any, _t: Path, _d: Path, _ctx: dict[str, Any], _s: int, **_kw: Any
    ) -> AuditResult:
        nonlocal audit_calls
        audit_calls += 1
        return AuditResult(
            output=AuditOutput(findings=[retested_aud1], summary="retest"),
            probes=[ProbeRecord(probe_id=1, code_sha256="sha1", rc=0)],
        )

    async def fake_assess(
        _m: Any,
        _t: Path,
        _d: Path,
        out: AuditOutput,
        _s: int,
        *,
        prior_finding_ids: Any = frozenset(),
        prior_findings: Any = (),
        **_kw: Any,
    ) -> AuditOutput:
        return apply_audit_assessment(
            out,
            AuditAssessment(
                items=[
                    AuditAssessmentItem(
                        finding_id="AUD-01",
                        verdict="downgrade",
                        reason="non-material formatting edge case",
                    )
                ]
            ),
            prior_finding_ids=prior_finding_ids,
            prior_findings=prior_findings,
        )

    monkeypatch.setattr(rev_mod, "audit_verifier", fake_audit)
    monkeypatch.setattr(rev_mod, "assess_audit_blockers", fake_assess)

    rep1 = asyncio.run(
        rev_mod.run_qa(
            task,
            None,
            rep_dir,
            model="test-model",
            audit_only=True,
            audit_workers=1,
        )
    )
    assert rep1["audit_status"] == "PASS"
    assert audit_calls == 1
    assert [(f["id"], f["severity"]) for f in rep1["findings"]] == [
        ("AUD-01", "warning")
    ]

    # Even if prior report still held must_fix AUD-01, cached audit.json validates cleanly.
    rep2 = asyncio.run(
        rev_mod.run_qa(
            task,
            None,
            rep_dir,
            model="test-model",
            audit_only=True,
            audit_workers=1,
        )
    )
    assert rep2["audit_status"] == "PASS"
    assert audit_calls == 1
    assert [(f["id"], f["severity"]) for f in rep2["findings"]] == [
        ("AUD-01", "warning")
    ]

    # After writing the updated warning report, rerunning also hits cache cleanly.
    rev_mod.write_report(rep_dir, rep1)
    rep3 = asyncio.run(
        rev_mod.run_qa(
            task,
            None,
            rep_dir,
            model="test-model",
            audit_only=True,
            audit_workers=1,
        )
    )
    assert rep3["audit_status"] == "PASS"
    assert audit_calls == 1
    assert [(f["id"], f["severity"]) for f in rep3["findings"]] == [
        ("AUD-01", "warning")
    ]
