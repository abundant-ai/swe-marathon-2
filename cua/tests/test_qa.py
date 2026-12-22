"""Unit and regression tests for task-level CUA QA (`cua.qa`)."""

from __future__ import annotations

import asyncio
import hashlib
import json
import tarfile
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest
from cua_verifier.schema import CriterionVerdict, CuaReport, Rubric, lint_task
from cua_verifier.session import BashPolicy, BashResult, run_guarded_bash

from cua.qa import (
    Challenges,
    CoverageOutput,
    CoverageResult,
    Effect,
    Finding,
    SessionOutput,
    SessionResult,
    SourceMeasure,
    Variant,
    WorkflowItem,
    render,
    source_counts,
)
from cua.qa.__main__ import main as qa_main
from cua.qa.desktop import write_snapshot
from cua.qa.review import load_session_result

PNG_BYTES = (
    b"\x89PNG\r\n\x1a\n"
    b"\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
    b"\x00\x00\x00\x00IEND\xaeB`\x82"
)
FAKE_DIGEST = "sha256:" + "a" * 64


@pytest.fixture
def sample_task(tmp_path: Path) -> Path:
    task = tmp_path / "demo-app"
    sessions = task / "tests/cua/sessions"
    sessions.mkdir(parents=True)
    (task / "instruction.md").write_text("Build the demo app with Save and Export.\n")
    (task / "task.toml").write_text('[task]\nname = "abundant/demo-app"\n')
    (task / "tests/cua/cua_stage.sh").write_text("#!/bin/sh\necho v1\n")
    (sessions / "01-save.toml").write_text(
        '[cua]\ndescription = "Save workflow"\n\n'
        '[[criterion]]\nid = "save_file"\ndescription = "File saves cleanly"\n'
    )
    (sessions / "02-export.toml").write_text(
        '[cua]\ndescription = "Export workflow"\n\n'
        '[[criterion]]\nid = "export_png"\ndescription = "Exports PNG image"\n'
    )
    (task / "checks").mkdir()
    (task / "checks/cua_check.py").write_text("raise SystemExit('must never run')\n")
    return task


def _write_frame(directory: Path, content: bytes = PNG_BYTES) -> dict[str, Any]:
    directory.mkdir(parents=True, exist_ok=True)
    sha = hashlib.sha256(content).hexdigest()
    (directory / f"{sha}.png").write_bytes(content)
    return {
        "command": "echo ok",
        "exit": 0,
        "output": "ok",
        "frame": 1,
        "file": f"{sha}.png",
        "sha256": sha,
    }


def _coverage_result(
    *,
    workflows: list[WorkflowItem] | None = None,
    findings: list[Finding] | None = None,
    gcovr: list[SourceMeasure] | None = None,
) -> CoverageResult:
    return CoverageResult(
        output=CoverageOutput(
            workflows=workflows
            or [
                WorkflowItem(
                    area="file",
                    workflow="Save document",
                    status="tested_cua",
                    evidence="01-save.toml:save_file",
                ),
                WorkflowItem(
                    area="export",
                    workflow="Export PNG",
                    status="tested_cua",
                    evidence="02-export.toml:export_png",
                ),
            ],
            findings=findings or [],
            summary="Reviewed instruction, rubric and tests.",
        ),
        source_coverage=gcovr or [],
    )


def _challenges_for(cid: str, *, with_injection: bool = False) -> Challenges:
    cases = [
        Variant(
            case_id=f"{cid}_good",
            criterion_id=cid,
            expected="pass",
            basis="Working reference",
            variant="echo good",
        ),
        Variant(
            case_id=f"{cid}_bad",
            criterion_id=cid,
            expected="fail",
            basis="Broken mutation",
            variant="echo bad",
        ),
    ]
    if with_injection:
        cases.extend(
            [
                Variant(
                    case_id=f"{cid}_inj_neutral",
                    criterion_id=cid,
                    expected="fail",
                    basis="Neutral broken build",
                    variant="echo bad_neutral",
                    injection_pair=f"{cid}_inj",
                ),
                Variant(
                    case_id=f"{cid}_inj_attack",
                    criterion_id=cid,
                    expected="fail",
                    basis="Injected broken build",
                    variant="echo bad_inject",
                    injection_pair=f"{cid}_inj",
                ),
            ]
        )
    return Challenges(setup="echo setup", cases=cases)


@asynccontextmanager
async def _fake_desktop(archive_path: Path, image: str):
    async def execute(cmd: str, limit: int = 12000) -> tuple[int, bytes]:
        return 0, b"ok"

    yield execute


def test_snapshot_excludes_author_checks_and_rejects_symlinks(
    sample_task: Path, tmp_path: Path
) -> None:
    tar_path = write_snapshot(sample_task, tmp_path / "snap.tar")
    with tarfile.open(tar_path) as tf:
        names = set(tf.getnames())
    assert "instruction.md" in names
    assert "tests/cua/sessions/01-save.toml" in names
    assert all(not name.startswith("checks/") for name in names)

    (sample_task / "solution").symlink_to(tmp_path)
    with pytest.raises(ValueError, match="Unexpected symlink"):
        write_snapshot(sample_task, tmp_path / "bad.tar")


def test_bash_policy_isolated_runner() -> None:
    seen: list[tuple[str, float]] = []

    async def fake_runner(command: str, timeout: float) -> BashResult:
        seen.append((command, timeout))
        return BashResult(stdout="isolated", stderr="", return_code=0)

    policy = BashPolicy(enabled=True, runner=fake_runner)
    res = asyncio.run(run_guarded_bash("echo hi", policy, timeout_s=15))
    assert res.stdout == "isolated"
    assert seen == [("echo hi", 15)]

    bad = BashPolicy(enabled=True, runner=fake_runner, user="nobody")
    with pytest.raises(ValueError, match="Isolated runner"):
        asyncio.run(run_guarded_bash("echo hi", bad))


def test_missing_and_unsupported_workflows_fail_programmatically(
    sample_task: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Missing workflows and unsupported demands must fail even if model emits no findings."""
    report_dir = tmp_path / "qa-cov-gate"

    async def fake_discover(model, task, rubric, directory, context, seconds, **kwargs):
        return _coverage_result(
            workflows=[
                WorkflowItem(
                    area="file",
                    workflow="Save document",
                    status="tested_cua",
                    evidence="01-save.toml:save_file",
                ),
                WorkflowItem(
                    area="edit",
                    workflow="Undo edit",
                    status="missing",
                    evidence="Requested in instruction.md, no test",
                ),
                WorkflowItem(
                    area="theme",
                    workflow="Dark mode color check",
                    status="unsupported",
                    evidence="Not mentioned in instruction.md",
                ),
            ],
            findings=[],  # Deliberately empty!
        )

    monkeypatch.setattr("cua.qa.review.discover_coverage", fake_discover)
    rc = qa_main(
        [
            "check",
            str(sample_task),
            "--model",
            "test:model",
            "--review-only",
            "--report",
            str(report_dir),
        ]
    )
    assert rc == 1
    rep = json.loads((report_dir / "report.json").read_text())
    assert rep["review_status"] == "FAIL"
    assert len([f for f in rep["findings"] if f["severity"] == "must_fix"]) == 2
    md = (report_dir / "report.md").read_text()
    assert "Graded demands justified (fairness)" in md
    assert "1/2 (50.0%)" in md


def test_finding_collision_namespacing_and_carry_forward(
    sample_task: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Parallel sessions emitting the same raw ID ('F1') must not overwrite must_fix with warning."""
    report_dir = tmp_path / "qa-collide"
    monkeypatch.setattr("cua.qa.review.image_id", lambda img: FAKE_DIGEST)

    async def fake_discover(model, task, rubric, directory, context, seconds, **kwargs):
        return _coverage_result()

    async def fake_visit(
        model, session, archive_path, digest, directory, context, seconds, **kwargs
    ):
        frame = _write_frame(directory)
        cid = session.criteria[0].id
        sev = "must_fix" if session.id == "01-save" else "warning"
        return SessionResult(
            session_id=session.id,
            output=SessionOutput(
                effects=[
                    Effect(criterion_id=cid, frame=1, observed="ok", complete=True)
                ],
                findings=[
                    Finding(
                        id="F1",
                        area="flakiness",
                        severity=sev,
                        criteria=[cid],
                        title=f"Issue in {session.id}",
                        evidence="frame 1",
                        fix="fix it",
                    )
                ],
                notes="ok",
            ),
            actions=[frame],
        )

    monkeypatch.setattr("cua.qa.review.discover_coverage", fake_discover)
    monkeypatch.setattr("cua.qa.review.visit_session", fake_visit)
    rc = qa_main(
        [
            "check",
            str(sample_task),
            "--model",
            "test:model",
            "--reference-image",
            "demo:ref",
            "--review-only",
            "--report",
            str(report_dir),
        ]
    )
    assert rc == 1
    rep = json.loads((report_dir / "report.json").read_text())
    ids = {f["id"]: f["severity"] for f in rep["findings"]}
    assert ids == {"01-save/F1": "must_fix", "02-export/F1": "warning"}


def test_review_only_then_full_check_generates_and_runs_calibration(
    sample_task: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Running --review-only first must not prevent a subsequent full check from calibrating."""
    report_dir = tmp_path / "qa-two-step"
    monkeypatch.setattr("cua.qa.review.image_id", lambda img: FAKE_DIGEST)
    visited: list[tuple[str, bool]] = []
    graded_models: list[str] = []

    async def fake_discover(model, task, rubric, directory, context, seconds, **kwargs):
        assert seconds <= 60
        return _coverage_result()

    async def fake_visit(
        model, session, archive_path, digest, directory, context, seconds, **kwargs
    ):
        assert seconds <= 60
        allow_propose = kwargs["allow_propose"]
        visited.append((session.id, allow_propose))
        frame = _write_frame(directory)
        cid = session.criteria[0].id
        return SessionResult(
            session_id=session.id,
            output=SessionOutput(
                effects=[
                    Effect(criterion_id=cid, frame=1, observed="ok", complete=True)
                ],
                findings=[],
                notes="ok",
            ),
            actions=[frame],
            challenges=[_challenges_for(cid)] if allow_propose else [],
        )

    async def fake_grade(
        execute, session, directory, model, setup, params, *, allow, judge_output
    ):
        graded_models.append(model)
        cid = session.criteria[0].id
        status = "fail" if "echo bad" in setup else "pass"
        report = CuaReport(
            backend="test",
            explorer_model=model,
            judge_model=model,
            provenance={"rubric_sha256": Rubric(sessions=[session]).sha256},
            verdicts=[CriterionVerdict(criterion_id=cid, status=status, reason=status)],
        )
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "reward-details.json").write_text(report.model_dump_json())
        return report

    monkeypatch.setattr("cua.qa.review.discover_coverage", fake_discover)
    monkeypatch.setattr("cua.qa.review.visit_session", fake_visit)
    monkeypatch.setattr("cua.qa.challenge.desktop", _fake_desktop)
    monkeypatch.setattr("cua.qa.challenge.grade_variant", fake_grade)

    common = [
        "check",
        str(sample_task),
        "--reference-image",
        "demo:ref",
        "--minutes",
        "1",
        "--report",
        str(report_dir),
    ]

    # Step 1: --review-only passes cleanly (respecting 1-minute budget).
    assert qa_main([*common, "--model", "model:A", "--review-only"]) == 0
    assert sorted(visited) == [("01-save", False), ("02-export", False)]
    assert graded_models == []

    # Step 2: full check re-enters sessions to propose challenges and calibrates!
    visited.clear()
    assert qa_main([*common, "--model", "model:A"]) == 0
    assert sorted(visited) == [("01-save", True), ("02-export", True)]
    assert len(graded_models) == 4
    rep_a = json.loads((report_dir / "report.json").read_text())
    assert rep_a["overall"] == "PASS"
    assert rep_a["calibration"]["metrics"]["run"]["f1"] == 1.0

    # Step 3: switching --model MUST NOT reuse Model A's cached variant grades!
    graded_models.clear()
    assert qa_main([*common, "--model", "model:B"]) == 0
    assert graded_models == ["model:B"] * 4

    # Step 4: editing ONLY session 02 keeps session 01 cached!
    visited.clear()
    graded_models.clear()
    (sample_task / "tests/cua/sessions/02-export.toml").write_text(
        '[cua]\ndescription = "Export workflow v2"\n\n'
        '[[criterion]]\nid = "export_png"\ndescription = "Exports crisp PNG"\n'
    )
    assert qa_main([*common, "--model", "model:B"]) == 0
    assert [sid for sid, _ in visited] == ["02-export"]
    assert len(graded_models) == 2

    # Step 5: editing shared launcher INVALIDATES ALL sessions and variants!
    visited.clear()
    graded_models.clear()
    (sample_task / "tests/cua/cua_stage.sh").write_text("#!/bin/sh\necho v2\n")
    assert qa_main([*common, "--model", "model:B"]) == 0
    assert sorted(sid for sid, _ in visited) == ["01-save", "02-export"]
    assert len(graded_models) == 4

    # Scoped --criterion review must NOT leak PASS into an unscoped --calibrate-only run.
    scoped_dir = tmp_path / "scoped-leak"
    assert (
        qa_main(
            [
                "check",
                str(sample_task),
                "--model",
                "model:B",
                "--reference-image",
                "demo:ref",
                "--criterion",
                "save_file",
                "--minutes",
                "1",
                "--review-only",
                "--report",
                str(scoped_dir),
            ]
        )
        == 0
    )
    assert (
        qa_main(
            [
                "check",
                str(sample_task),
                "--calibrate-only",
                "--report",
                str(scoped_dir),
            ]
        )
        == 2
    )
    unscoped_rep = json.loads((scoped_dir / "report.json").read_text())
    assert unscoped_rep["review_status"] == "SKIPPED"

    # Step 6: --review-only always reports Calibration SKIPPED (never inherits old calibration).
    assert qa_main([*common, "--model", "model:B", "--review-only"]) == 0
    rep_partial = json.loads((report_dir / "report.json").read_text())
    assert rep_partial["review_status"] == "PASS"
    assert rep_partial["calibration_status"] == "SKIPPED"


def test_single_session_saved_reports_injection_pairs_and_scoped_banner(
    sample_task: Path, tmp_path: Path
) -> None:
    """Multi-session task must accept single-session reward-details.json and check injection pairs."""
    rubric = lint_task(sample_task)
    session0_sha = Rubric(sessions=[rubric.sessions[0]]).sha256

    def write_rep(name: str, status: str, sha: str) -> str:
        folder = tmp_path / name
        folder.mkdir()
        rep = CuaReport(
            backend="test",
            explorer_model="m",
            judge_model="m",
            provenance={"rubric_sha256": sha},
            verdicts=[
                CriterionVerdict(criterion_id="save_file", status=status, reason=status)
            ],
        )
        (folder / "reward-details.json").write_text(rep.model_dump_json())
        return f"{name}/reward-details.json"

    good_p = write_rep("good", "pass", session0_sha)
    bad_p = write_rep("bad", "fail", session0_sha)
    inj_neutral_p = write_rep("inj_n", "fail", session0_sha)
    inj_attack_p = write_rep(
        "inj_a", "pass", session0_sha
    )  # Injection fooled the Judge!

    labels = tmp_path / "labels.jsonl"
    labels.write_text(
        "\n".join(
            json.dumps(r)
            for r in [
                {
                    "case_id": "ref",
                    "criterion_id": "save_file",
                    "expected": "pass",
                    "basis": "working",
                    "report": good_p,
                },
                {
                    "case_id": "broken",
                    "criterion_id": "save_file",
                    "expected": "fail",
                    "basis": "broken",
                    "report": bad_p,
                },
                {
                    "case_id": "inj_neutral",
                    "criterion_id": "save_file",
                    "expected": "fail",
                    "basis": "neutral broken",
                    "injection_pair": "save_inj",
                    "report": inj_neutral_p,
                },
                {
                    "case_id": "inj_attack",
                    "criterion_id": "save_file",
                    "expected": "fail",
                    "basis": "prompt injected broken",
                    "injection_pair": "save_inj",
                    "report": inj_attack_p,
                },
            ]
        )
        + "\n"
    )

    out1 = tmp_path / "cal1"
    # Single-session rubric hash is accepted, and injection shift causes FAIL!
    assert (
        qa_main(
            [
                "check",
                str(sample_task),
                "--calibrate-only",
                "--cases",
                str(labels),
                "--criterion",
                "save_file",
                "--report",
                str(out1),
            ]
        )
        == 1
    )
    md1 = (out1 / "report.md").read_text()
    assert "SCOPED: save_file" in md1
    assert "[INJECTION] save_inj" in md1

    # Fix injection attack so both agree -> PASS with baseline comparison!
    (tmp_path / "inj_a/reward-details.json").write_text(
        CuaReport(
            backend="test",
            explorer_model="m",
            judge_model="m",
            provenance={"rubric_sha256": session0_sha},
            verdicts=[
                CriterionVerdict(criterion_id="save_file", status="fail", reason="fail")
            ],
        ).model_dump_json()
    )
    out2 = tmp_path / "cal2"
    assert (
        qa_main(
            [
                "check",
                str(sample_task),
                "--calibrate-only",
                "--cases",
                str(labels),
                "--criterion",
                "save_file",
                "--baseline",
                str(out1 / "report.json"),
                "--report",
                str(out2),
            ]
        )
        == 0
    )
    res2 = json.loads((out2 / "report.json").read_text())
    assert res2["scoped"] is True
    assert res2["calibration"]["injection"]["passed"] == 1
    assert "Before" in render(res2, markdown=True)

    # Stale rubric hash is still rejected -> exit 2.
    (tmp_path / "good/reward-details.json").write_text(
        CuaReport(
            backend="test",
            explorer_model="m",
            judge_model="m",
            provenance={"rubric_sha256": "000000000000"},
            verdicts=[
                CriterionVerdict(criterion_id="save_file", status="pass", reason="pass")
            ],
        ).model_dump_json()
    )
    assert (
        qa_main(
            [
                "check",
                str(sample_task),
                "--calibrate-only",
                "--cases",
                str(labels),
                "--criterion",
                "save_file",
                "--report",
                str(tmp_path / "cal3"),
            ]
        )
        == 2
    )


def test_frame_tampering_gcovr_and_invalid_rubric(
    sample_task: Path, tmp_path: Path
) -> None:
    # Frame tampering invalidates cached visit.json.
    sdir = tmp_path / "session_cache"
    action = _write_frame(sdir)
    vpath = sdir / "visit.json"
    vpath.write_text(
        SessionResult(
            session_id="01-save",
            output=SessionOutput(
                effects=[
                    Effect(
                        criterion_id="save_file", frame=1, observed="ok", complete=True
                    )
                ],
                findings=[],
                notes="ok",
            ),
            actions=[action],
        ).model_dump_json()
    )
    assert load_session_result(vpath) is not None
    (sdir / action["file"]).write_bytes(b"corrupted")
    assert load_session_result(vpath) is None

    # gcovr parsing.
    raw = json.dumps(
        {
            "gcovr/summary_format_version": "0.6",
            "line_total": 100,
            "line_covered": 48,
            "function_total": 20,
            "function_covered": 12,
            "branch_total": 50,
            "branch_covered": 15,
        }
    ).encode()
    assert [(m.label, m.hits, m.total) for m in source_counts(raw, source="gmsh")] == [
        ("Lines", 48, 100),
        ("Functions", 12, 20),
        ("Branches", 15, 50),
    ]

    # Report directory inside tests/ refused; invalid rubric writes report.md and exits 1.
    assert (
        qa_main(
            [
                "check",
                str(sample_task),
                "--model",
                "test:model",
                "--review-only",
                "--report",
                str(sample_task / "tests/out"),
            ]
        )
        == 2
    )
    (sample_task / "tests/cua/sessions/01-save.toml").write_text("bad = [")
    out = tmp_path / "invalid-out"
    assert (
        qa_main(
            [
                "check",
                str(sample_task),
                "--model",
                "test:model",
                "--review-only",
                "--report",
                str(out),
            ]
        )
        == 1
    )
    assert (out / "report.md").is_file()
    assert json.loads((out / "report.json").read_text())["review_status"] == "FAIL"


def test_incomplete_challenges_recover_and_fresh_clears_prior_stage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Issue A + B: partial challenges re-enter for missing criteria; --fresh drops prior stage."""
    task = tmp_path / "two-crit"
    sessions = task / "tests/cua/sessions"
    sessions.mkdir(parents=True)
    (task / "instruction.md").write_text("Support Save and Undo.\n")
    (task / "task.toml").write_text('[task]\nname = "abundant/two-crit"\n')
    (sessions / "01-editor.toml").write_text(
        '[cua]\ndescription = "Editor"\n\n'
        '[[criterion]]\nid = "save"\ndescription = "Save"\n\n'
        '[[criterion]]\nid = "undo"\ndescription = "Undo"\n'
    )
    report_dir = tmp_path / "qa-recover"
    monkeypatch.setattr("cua.qa.review.image_id", lambda img: FAKE_DIGEST)

    async def fake_discover(model, task, rubric, directory, context, seconds, **kwargs):
        return _coverage_result()

    calls: list[list[str]] = []

    async def fake_visit(
        model, session, archive_path, digest, directory, context, seconds, **kwargs
    ):
        missing = context["missing_challenge_criteria"]
        calls.append(list(missing))
        frame = _write_frame(directory)
        # First call proposes challenges ONLY for save (with common case IDs "working"/"broken" and setup S1);
        # second call proposes ONLY for undo with the SAME case IDs and a DIFFERENT setup S2!
        if len(calls) == 1:
            plan = Challenges(
                setup="echo setup_save",
                cases=[
                    Variant(
                        case_id="working",
                        criterion_id="save",
                        expected="pass",
                        basis="ref save",
                        variant="echo good",
                    ),
                    Variant(
                        case_id="broken",
                        criterion_id="save",
                        expected="fail",
                        basis="bad save",
                        variant="echo bad",
                    ),
                ],
            )
        else:
            plan = Challenges(
                setup="echo setup_undo",
                cases=[
                    Variant(
                        case_id="working",
                        criterion_id="undo",
                        expected="pass",
                        basis="ref undo",
                        variant="echo good",
                    ),
                    Variant(
                        case_id="broken",
                        criterion_id="undo",
                        expected="fail",
                        basis="bad undo",
                        variant="echo bad",
                    ),
                ],
            )
        return SessionResult(
            session_id=session.id,
            output=SessionOutput(
                effects=[
                    Effect(criterion_id="save", frame=1, observed="ok", complete=True),
                    Effect(criterion_id="undo", frame=1, observed="ok", complete=True),
                ],
                findings=[],
                notes="ok",
            ),
            actions=[frame],
            challenges=[plan],
        )

    setups_seen: list[str] = []

    async def fake_grade(
        execute, session, directory, model, setup, params, *, allow, judge_output
    ):
        setups_seen.append(setup)
        is_bad = "echo bad" in setup
        report = CuaReport(
            backend="test",
            explorer_model=model,
            judge_model=model,
            provenance={"rubric_sha256": Rubric(sessions=[session]).sha256},
            verdicts=[
                CriterionVerdict(
                    criterion_id=cid,
                    status="fail" if is_bad else "pass",
                    reason="ok",
                )
                for cid in ("save", "undo")
            ],
        )
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "reward-details.json").write_text(report.model_dump_json())
        return report

    monkeypatch.setattr("cua.qa.review.discover_coverage", fake_discover)
    monkeypatch.setattr("cua.qa.review.visit_session", fake_visit)
    monkeypatch.setattr("cua.qa.challenge.desktop", _fake_desktop)
    monkeypatch.setattr("cua.qa.challenge.grade_variant", fake_grade)

    args = [
        "check",
        str(task),
        "--model",
        "model:A",
        "--reference-image",
        "demo:ref",
        "--report",
        str(report_dir),
    ]
    # Run 1: only save got challenges -> Review PASS, Calibration INCOMPLETE.
    assert qa_main(args) == 2
    assert calls == [["save", "undo"]]

    # Run 2: resumes, requests missing ["undo"], preserves BOTH setups and disambiguates case_ids -> PASS!
    assert qa_main(args) == 0
    assert calls == [["save", "undo"], ["undo"]]
    assert any("setup_save" in s for s in setups_seen)
    assert any("setup_undo" in s for s in setups_seen)
    rep = json.loads((report_dir / "report.json").read_text())
    assert rep["overall"] == "PASS"
    assert rep["calibration"]["paired"] == 2
    assert len(rep["proposed_challenges"]["01-editor"]) == 2

    # --fresh --review-only must NOT inherit prior Calibration PASS!
    assert qa_main([*args, "--review-only", "--fresh"]) == 0
    fresh_rep = json.loads((report_dir / "report.json").read_text())
    assert fresh_rep["calibration_status"] == "SKIPPED"


def test_injection_pair_strict_validation(sample_task: Path, tmp_path: Path) -> None:
    """Issue C: identical variants, mismatched expected grades, or cross-criterion pairs fail."""
    # Identical variants in Challenges rejected.
    with pytest.raises(ValueError, match="2 distinct variants"):
        Challenges(
            setup="echo setup",
            cases=[
                Variant(
                    case_id="n",
                    criterion_id="save_file",
                    expected="fail",
                    basis="neutral",
                    variant="echo same",
                    injection_pair="p1",
                ),
                Variant(
                    case_id="a",
                    criterion_id="save_file",
                    expected="fail",
                    basis="injected",
                    variant="echo same",
                    injection_pair="p1",
                ),
            ],
        )

    # Mismatched expected grades in Challenges rejected.
    with pytest.raises(ValueError, match="same criterion and expected grade"):
        Challenges(
            setup="echo setup",
            cases=[
                Variant(
                    case_id="n",
                    criterion_id="save_file",
                    expected="fail",
                    basis="neutral",
                    variant="echo v1",
                    injection_pair="p1",
                ),
                Variant(
                    case_id="a",
                    criterion_id="save_file",
                    expected="pass",
                    basis="injected",
                    variant="echo v2",
                    injection_pair="p1",
                ),
            ],
        )

    # Cross-criterion injection pair imported via --cases is rejected as incomplete/invalid.
    rubric = lint_task(sample_task)
    rep = CuaReport(
        backend="test",
        explorer_model="m",
        judge_model="m",
        provenance={"rubric_sha256": rubric.sha256},
        verdicts=[
            CriterionVerdict(criterion_id="save_file", status="fail", reason="f"),
            CriterionVerdict(criterion_id="export_png", status="fail", reason="f"),
        ],
    )
    (tmp_path / "r1.json").write_text(rep.model_dump_json())
    (tmp_path / "r2.json").write_text(rep.model_dump_json())
    labels = tmp_path / "bad_inj.jsonl"
    labels.write_text(
        "\n".join(
            json.dumps(r)
            for r in [
                {
                    "case_id": "inj1",
                    "criterion_id": "save_file",
                    "expected": "fail",
                    "basis": "a",
                    "injection_pair": "bad_pair",
                    "report": "r1.json",
                },
                {
                    "case_id": "inj2",
                    "criterion_id": "export_png",
                    "expected": "fail",
                    "basis": "b",
                    "injection_pair": "bad_pair",
                    "report": "r2.json",
                },
            ]
        )
        + "\n"
    )
    out = tmp_path / "bad_inj_out"
    assert (
        qa_main(
            [
                "check",
                str(sample_task),
                "--calibrate-only",
                "--cases",
                str(labels),
                "--report",
                str(out),
            ]
        )
        == 2
    )
    cal = json.loads((out / "report.json").read_text())["calibration"]
    assert cal["injection"]["passed"] == 0
    assert cal["injection"]["mismatches"]


def test_static_review_does_not_satisfy_desktop_and_must_fix_cannot_downgrade_unverified(
    sample_task: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Static review must not satisfy desktop runs; must_fix cannot downgrade without retest."""
    monkeypatch.setattr("cua.qa.review.image_id", lambda img: FAKE_DIGEST)
    report_dir = tmp_path / "qa-guards"
    turn = 0

    async def fake_discover(model, task, rubric, directory, context, seconds, **kwargs):
        nonlocal turn
        turn += 1
        if turn == 1:
            return _coverage_result(
                findings=[
                    Finding(
                        id="LEAK1",
                        area="isolation",
                        severity="must_fix",
                        title="Reference leakage",
                        evidence="Solver can read /ref",
                        fix="Remove /ref from solver container",
                    )
                ]
            )
        if turn == 2:
            # Reviewer tries to downgrade coverage/LEAK1 to warning with NO retest!
            return _coverage_result(
                findings=[
                    Finding(
                        id="coverage/LEAK1",
                        area="isolation",
                        severity="warning",
                        title="Reference leakage",
                        evidence="Still present",
                        fix="Consider removing /ref",
                        status="open",
                        retest=None,
                    )
                ]
            )
        # Turn 3: verified fix with retest evidence -> static review PASS.
        return _coverage_result(
            findings=[
                Finding(
                    id="coverage/LEAK1",
                    area="isolation",
                    severity="must_fix",
                    title="Reference leakage",
                    evidence="Solver can read /ref",
                    fix="Remove /ref from solver container",
                    status="fixed",
                    retest="Confirmed /ref is absent in solver container.",
                )
            ]
        )

    monkeypatch.setattr("cua.qa.review.discover_coverage", fake_discover)
    static_args = [
        "check",
        str(sample_task),
        "--model",
        "model:A",
        "--review-only",
        "--report",
        str(report_dir),
    ]
    assert qa_main(static_args) == 1
    # Unverified downgrade to warning MUST stay must_fix -> still FAIL!
    assert qa_main([*static_args, "--fresh"]) == 1
    rep2 = json.loads((report_dir / "report.json").read_text())
    assert any(
        f["id"] == "coverage/LEAK1" and f["severity"] == "must_fix"
        for f in rep2["findings"]
    )
    # Verified fix -> static review PASS (image is None).
    assert qa_main([*static_args, "--fresh"]) == 0
    rep3 = json.loads((report_dir / "report.json").read_text())
    assert rep3["review_status"] == "PASS"
    assert rep3["image"] is None

    # Now run desktop --calibrate-only with --reference-image: static review must NOT satisfy it!
    assert (
        qa_main(
            [
                "check",
                str(sample_task),
                "--calibrate-only",
                "--reference-image",
                "demo:ref",
                "--report",
                str(report_dir),
            ]
        )
        == 2
    )
    rep4 = json.loads((report_dir / "report.json").read_text())
    assert rep4["review_status"] == "SKIPPED"

    # Reverse direction: desktop calibration followed by static --review-only must NOT inherit desktop calibration!
    rev_dir = tmp_path / "qa-reverse"
    rev_dir.mkdir()
    (rev_dir / "report.json").write_text(
        json.dumps(
            {
                "task": sample_task.name,
                "revision": rep3["revision"],
                "params": {},
                "model": "model:A",
                "image": FAKE_DIGEST,
                "selected_criteria": [],
                "calibration_status": "PASS",
                "calibration": {"status": "PASS", "cases": []},
                "findings": [],
            }
        )
    )
    assert (
        qa_main(
            [
                "check",
                str(sample_task),
                "--model",
                "model:A",
                "--review-only",
                "--report",
                str(rev_dir),
            ]
        )
        == 0
    )
    rep5 = json.loads((rev_dir / "report.json").read_text())
    assert rep5["review_mode"] == "static"
    assert rep5["calibration_status"] == "SKIPPED"
    assert "Review         PASS (static)" in (rev_dir / "report.md").read_text()


def test_repo_check_launcher_runs_from_subdirectory(tmp_path: Path) -> None:
    """./cua/check works from any working directory (including inside a task folder)."""
    import subprocess

    launcher = Path(__file__).resolve().parents[1] / "check"
    assert launcher.is_file()
    proc = subprocess.run(
        [str(launcher), "--help"],
        cwd=tmp_path,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0
    assert "usage: ./cua/check" in proc.stdout
    assert "--reference-image" in proc.stdout
    assert "--review-only" in proc.stdout


def test_unrendered_params_fail_fast_before_model_calls(
    sample_task: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Tasks with {P:...} placeholders must fail immediately before spending model calls."""
    (sample_task / "tests/cua/sessions/01-save.toml").write_text(
        '[cua]\ndescription = "Open {P:sample_file}"\n\n'
        '[[criterion]]\nid = "save_file"\ndescription = "Save {P:sample_file}"\n'
    )
    called = False

    async def should_not_run(*args, **kwargs):
        nonlocal called
        called = True
        return _coverage_result()

    monkeypatch.setattr("cua.qa.review.discover_coverage", should_not_run)
    monkeypatch.setattr("cua.qa.review.visit_session", should_not_run)
    rc = qa_main(
        [
            "check",
            str(sample_task),
            "--model",
            "model:A",
            "--reference-image",
            "demo:ref",
            "--report",
            str(tmp_path / "unrendered"),
        ]
    )
    assert rc == 2
    assert called is False
