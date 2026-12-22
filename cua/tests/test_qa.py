"""Unit tests for task-level CUA QA (`cua.qa`)."""

from __future__ import annotations

import asyncio
import hashlib
import json
import tarfile
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest
from cua_verifier.schema import CriterionVerdict, CuaReport, lint_task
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
    (sessions / "01-save.toml").write_text(
        '[cua]\ndescription = "Save workflow"\n\n'
        '[[criterion]]\nid = "save_file"\ndescription = "File saves cleanly"\n'
    )
    (sessions / "02-export.toml").write_text(
        '[cua]\ndescription = "Export workflow"\n\n'
        '[[criterion]]\nid = "export_png"\ndescription = "Exports PNG image"\n'
    )
    # Author-only files must never enter the isolated container snapshot.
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
    *, findings: list[Finding] | None = None, gcovr: list[SourceMeasure] | None = None
) -> CoverageResult:
    return CoverageResult(
        output=CoverageOutput(
            workflows=[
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


def test_static_review_warnings_pass_and_must_fix_carries_forward(
    sample_task: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    report_dir = tmp_path / "qa-out"
    calls: list[dict[str, Any]] = []

    async def fake_discover(model, task, rubric, directory, context, seconds, **kwargs):
        calls.append(context)
        if len(calls) == 1:
            return _coverage_result(
                findings=[
                    Finding(
                        id="F1",
                        area="alignment",
                        severity="must_fix",
                        criteria=["save_file"],
                        title="Missing format in brief",
                        evidence="01-save.toml vs instruction.md",
                        fix="Document save format in instruction.md",
                    ),
                    Finding(
                        id="W1",
                        area="coverage",
                        severity="warning",
                        title="Undo shortcut untested",
                        evidence="No Ctrl+Z criterion",
                        fix="Consider adding undo check",
                    ),
                ]
            )
        if len(calls) == 2:
            # Reviewer omits F1 without fixing it: F1 must still carry forward!
            return _coverage_result(
                findings=[
                    Finding(
                        id="W1",
                        area="coverage",
                        severity="warning",
                        title="Undo shortcut untested",
                        evidence="No Ctrl+Z criterion",
                        fix="Consider adding undo check",
                    )
                ]
            )
        # Third run verifies F1 fixed; W1 remains warning (non-blocking).
        return _coverage_result(
            findings=[
                Finding(
                    id="F1",
                    area="alignment",
                    severity="must_fix",
                    criteria=["save_file"],
                    title="Missing format in brief",
                    evidence="01-save.toml vs instruction.md",
                    fix="Document save format in instruction.md",
                    status="fixed",
                    retest="Verified instruction.md now specifies save format.",
                ),
                Finding(
                    id="W1",
                    area="coverage",
                    severity="warning",
                    title="Undo shortcut untested",
                    evidence="No Ctrl+Z criterion",
                    fix="Consider adding undo check",
                ),
            ]
        )

    monkeypatch.setattr("cua.qa.review.discover_coverage", fake_discover)
    base = [
        "check",
        str(sample_task),
        "--model",
        "test:model",
        "--review-only",
        "--report",
        str(report_dir),
    ]

    # Pass 1: F1 must_fix fails.
    assert qa_main(base) == 1
    r1 = json.loads((report_dir / "report.json").read_text())
    assert r1["overall"] == "FAIL"
    assert r1["review_status"] == "FAIL"
    assert r1["calibration_status"] == "SKIPPED"

    # Pass 2 (--fresh): F1 omitted by model still carries forward -> FAIL.
    assert qa_main([*base, "--fresh"]) == 1
    assert any(f["id"] == "F1" for f in calls[1]["previous_findings"])
    r2 = json.loads((report_dir / "report.json").read_text())
    assert any(f["id"] == "F1" and f["status"] == "open" for f in r2["findings"])

    # Pass 3 (--fresh): F1 fixed, W1 warning remains -> PASS (warnings never block).
    assert qa_main([*base, "--fresh"]) == 0
    r3 = json.loads((report_dir / "report.json").read_text())
    assert r3["overall"] == "PASS"
    assert r3["review_status"] == "PASS"
    md = (report_dir / "report.md").read_text()
    assert "Warnings (non-blocking)" in md
    assert "W1" in md
    assert "Fixed on retest" in md


def test_parallel_sessions_incremental_cache_and_frame_integrity(
    sample_task: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    report_dir = tmp_path / "qa-desktop"
    monkeypatch.setattr("cua.qa.review.image_id", lambda img: FAKE_DIGEST)

    active = 0
    peak = 0
    visited: list[str] = []

    async def fake_discover(model, task, rubric, directory, context, seconds, **kwargs):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.05)
        active -= 1
        return _coverage_result(
            gcovr=[SourceMeasure(label="Lines", hits=420, total=1000, source="desktop")]
        )

    async def fake_visit(
        model, session, archive_path, digest, directory, context, seconds, **kwargs
    ):
        nonlocal active, peak
        visited.append(session.id)
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.05)
        active -= 1
        frame_action = _write_frame(directory)
        return SessionResult(
            session_id=session.id,
            output=SessionOutput(
                effects=[
                    Effect(
                        criterion_id=session.criteria[0].id,
                        frame=1,
                        observed="Verified on reference desktop",
                        complete=True,
                    )
                ],
                findings=[],
                notes=f"Exercised {session.id}",
            ),
            actions=[frame_action],
        )

    monkeypatch.setattr("cua.qa.review.discover_coverage", fake_discover)
    monkeypatch.setattr("cua.qa.review.visit_session", fake_visit)

    args = [
        "check",
        str(sample_task),
        "--model",
        "test:model",
        "--reference-image",
        "demo:ref",
        "--review-only",
        "--concurrency",
        "3",
        "--report",
        str(report_dir),
    ]

    # Cold run: coverage + 2 sessions execute in parallel.
    assert qa_main(args) == 0
    assert peak >= 2
    assert sorted(visited) == ["01-save", "02-export"]
    md = (report_dir / "report.md").read_text()
    assert "Reference source coverage (measured)" in md
    assert "420/1,000" in md

    # Edit ONLY session 02: session 01 MUST stay cached; only session 02 reruns.
    visited.clear()
    (sample_task / "tests/cua/sessions/02-export.toml").write_text(
        '[cua]\ndescription = "Export workflow v2"\n\n'
        '[[criterion]]\nid = "export_png"\ndescription = "Exports valid PNG image"\n'
    )
    assert qa_main(args) == 0
    assert visited == ["02-export"]

    # Tampering with a cached PNG invalidates load_session_result.
    visit_file = next((report_dir / "sessions").rglob("visit.json"))
    assert load_session_result(visit_file) is not None
    png = next(visit_file.parent.glob("*.png"))
    png.write_bytes(b"corrupted")
    assert load_session_result(visit_file) is None

    # --fresh forces both sessions to rerun.
    visited.clear()
    assert qa_main([*args, "--fresh"]) == 0
    assert sorted(visited) == ["01-save", "02-export"]


def test_full_stage_a_plus_stage_b_calibration_pass_and_fail(
    sample_task: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    report_dir = tmp_path / "qa-full"
    monkeypatch.setattr("cua.qa.review.image_id", lambda img: FAKE_DIGEST)

    async def fake_discover(model, task, rubric, directory, context, seconds, **kwargs):
        return _coverage_result()

    async def fake_visit(
        model, session, archive_path, digest, directory, context, seconds, **kwargs
    ):
        frame_action = _write_frame(directory)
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
            actions=[frame_action],
            challenges=Challenges(
                setup="echo setup",
                cases=[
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
                ],
            ),
        )

    @asynccontextmanager
    async def fake_desktop(archive_path: Path, image: str):
        async def execute(cmd: str, limit: int = 12000) -> tuple[int, bytes]:
            return 0, b"ok"

        yield execute

    def make_grade(miss_defect: bool):
        async def fake_grade(
            execute, session, directory, model, setup, params, *, allow, judge_output
        ):
            cid = session.criteria[0].id
            is_bad = "echo bad" in setup
            status = "pass" if (not is_bad or miss_defect) else "fail"
            report = CuaReport(
                backend="test",
                explorer_model=model,
                judge_model=model,
                provenance={
                    "rubric_sha256": lint_task(sample_task)
                    .sessions[0 if cid == "save_file" else 1]
                    .model_dump_json()
                },
                verdicts=[
                    CriterionVerdict(criterion_id=cid, status=status, reason=status)
                ],
            )
            # Store real single-session sha256 so cache check passes.
            from cua_verifier.schema import Rubric

            report.provenance["rubric_sha256"] = Rubric(sessions=[session]).sha256
            directory.mkdir(parents=True, exist_ok=True)
            (directory / "reward-details.json").write_text(report.model_dump_json())
            return report

        return fake_grade

    monkeypatch.setattr("cua.qa.review.discover_coverage", fake_discover)
    monkeypatch.setattr("cua.qa.review.visit_session", fake_visit)
    monkeypatch.setattr("cua.qa.challenge.desktop", fake_desktop)
    monkeypatch.setattr("cua.qa.challenge.grade_variant", make_grade(miss_defect=False))

    args = [
        "check",
        str(sample_task),
        "--model",
        "test:model",
        "--reference-image",
        "demo:ref",
        "--report",
        str(report_dir),
    ]
    assert qa_main(args) == 0
    ok_report = json.loads((report_dir / "report.json").read_text())
    assert ok_report["overall"] == "PASS"
    assert ok_report["review_status"] == "PASS"
    assert ok_report["calibration_status"] == "PASS"
    assert ok_report["calibration"]["metrics"]["run"]["f1"] == 1.0

    # Now make the verifier miss the defective variant -> Calibration FAIL, Review still PASS.
    monkeypatch.setattr("cua.qa.challenge.grade_variant", make_grade(miss_defect=True))
    assert qa_main([*args, "--fresh"]) == 1
    bad_report = json.loads((report_dir / "report.json").read_text())
    assert bad_report["overall"] == "FAIL"
    assert bad_report["review_status"] == "PASS"
    assert bad_report["calibration_status"] == "FAIL"
    assert bad_report["calibration"]["metrics"]["run"]["fn"] == 2
    assert "[FN]" in (report_dir / "report.md").read_text()


def test_calibrate_only_cases_and_baseline_and_stale_rubric(
    sample_task: Path, tmp_path: Path
) -> None:
    rubric = lint_task(sample_task)
    good_dir = tmp_path / "good"
    bad_dir = tmp_path / "bad"
    good_dir.mkdir()
    bad_dir.mkdir()

    def write_report(path: Path, statuses: dict[str, str], sha: str) -> None:
        report = CuaReport(
            backend="test",
            explorer_model="m",
            judge_model="m",
            provenance={"rubric_sha256": sha},
            verdicts=[
                CriterionVerdict(criterion_id=cid, status=st, reason=st)
                for cid, st in statuses.items()
            ],
        )
        path.write_text(report.model_dump_json())

    write_report(
        good_dir / "reward-details.json",
        {"save_file": "pass", "export_png": "pass"},
        rubric.sha256,
    )
    write_report(
        bad_dir / "reward-details.json",
        {"save_file": "pass", "export_png": "fail"},
        rubric.sha256,
    )
    labels = tmp_path / "labels.jsonl"
    labels.write_text(
        "\n".join(
            json.dumps(row)
            for row in [
                {
                    "case_id": "ref_save",
                    "criterion_id": "save_file",
                    "expected": "pass",
                    "basis": "reference",
                    "report": "good/reward-details.json",
                },
                {
                    "case_id": "bad_save",
                    "criterion_id": "save_file",
                    "expected": "fail",
                    "basis": "broken save",
                    "report": "bad/reward-details.json",
                },
            ]
        )
        + "\n"
    )

    out1 = tmp_path / "cal1"
    # Before fix: bad_save falsely passed -> FN -> exit 1.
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

    # Fix bad_save -> now fails as expected -> PASS with baseline comparison!
    write_report(
        bad_dir / "reward-details.json",
        {"save_file": "fail", "export_png": "fail"},
        rubric.sha256,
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
    assert res2["calibration"]["before"]["metrics"]["run"]["fn"] == 1
    assert res2["calibration"]["metrics"]["run"]["fn"] == 0
    assert "Before" in render(res2, markdown=True)

    # Stale rubric digest is rejected -> INCOMPLETE (exit 2).
    write_report(
        good_dir / "reward-details.json",
        {"save_file": "pass", "export_png": "pass"},
        "000000000000",
    )
    out3 = tmp_path / "cal3"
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
                str(out3),
            ]
        )
        == 2
    )


def test_gcovr_source_counts_and_report_dir_guard(
    sample_task: Path, tmp_path: Path
) -> None:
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
    parsed = source_counts(raw, source="gmsh")
    assert [(m.label, m.hits, m.total) for m in parsed] == [
        ("Lines", 48, 100),
        ("Functions", 12, 20),
        ("Branches", 15, 50),
    ]
    with pytest.raises(ValueError, match="gcovr"):
        source_counts(b'{"line_total": 10}')

    # Report directory inside tests/ must be refused.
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

    # Invalid rubric exits 1 and still writes report.md.
    (sample_task / "tests/cua/sessions/01-save.toml").write_text("not valid toml = [")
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
