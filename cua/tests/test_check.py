"""Pre-trial control checks, using only tiny local reports and fixtures."""

import json
from pathlib import Path

import pytest
from cua_verifier.cli import main
from cua_verifier.schema import lint_task


@pytest.fixture
def task(tmp_path: Path) -> Path:
    """Create one binary and one three-level criterion."""
    gui = tmp_path / "tests/cua"
    gui.mkdir(parents=True)
    (gui / "sample.toml").write_text(
        '[[criterion]]\nid="save"\ndescription="Saved state"\n'
        '[[criterion]]\nid="edit"\ndescription="Edit"\ntype="rubric"\n'
        'levels=["none","some","all"]\n'
    )
    (tmp_path / "checks").mkdir()
    return tmp_path


def probe(task, *grades):
    """Write a local probe driver with known (expected, measured) pairs."""
    rows = [
        {
            "kind": "probe",
            "case_id": str(i),
            "criterion_id": "edit",
            "basis": "readback",
            "expected": a,
            "status": b,
        }
        for i, (a, b) in enumerate(grades)
    ]
    (task / "checks/cua_check.py").write_text(
        "".join(f"print({json.dumps(row)!r})\n" for row in rows)
    )


def test_focused_check_and_unpaired(task, capsys):
    assert main(["check", str(task), "--quick"]) == 2
    probe(task, ("pass", "pass"), ("fail", "fail"))
    args = ["check", str(task), "--quick"]
    assert main(args) == 2
    assert "Missing working or broken cases: save" in capsys.readouterr().out
    assert main([*args, "--criterion", "edit", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["paired"] == 1 and data["metrics"]["probe"]["f1"] == 1
    assert main([*args, "--criterion", "typo"]) == 2


def test_control_gaps(task: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Report which side to add and keep blocked controls out of coverage."""
    probe(task, ("pass", "pass"), ("fail", "error"))
    assert main(["check", str(task), "--quick", "--json"]) == 2
    data = json.loads(capsys.readouterr().out)
    assert data["missing_controls"]["probe"] == {
        "working": ["save"],
        "defective": ["edit", "save"],
    }
    assert data["errors"] == 1 and data["paired"] == 0


def test_binary_and_grade_disagreement(task, capsys):
    probe(task, ("pass", "fail"), ("partial", "pass"), ("fail", "partial"))
    assert main(["check", str(task), "--criterion", "edit"]) == 1
    out = capsys.readouterr().out
    assert "FP " in out and "FN " in out and "LEVEL " in out
    assert "mismatches" in out and "f1=0.5" in out


def test_malformed_driver_cannot_pass(task):
    probe(task, ("pass", "pass"), ("fail", "fail"))
    file = task / "checks/cua_check.py"
    source = file.read_text()
    for bad in (source, "raise SystemExit(1)", "print('not a row')"):
        file.write_text(source + bad)
        assert main(["check", str(task), "--criterion", "edit"]) == 2


def test_saved_controls(task, capsys):
    # Scoring saved reports must not execute the task author driver.
    (task / "checks/cua_check.py").write_text("raise SystemExit(19)")
    labels = task / "cases.jsonl"
    args = ["check", str(task), "--cases", str(labels), "--criterion", "save", "--json"]
    rows = []
    for grade in ["pass", "fail"]:
        report = {
            "backend": "rejudge",
            "explorer_model": "saved",
            "provenance": {"rubric_sha256": lint_task(task).sha256},
            "verdicts": [
                {"criterion_id": "save", "status": grade, "reason": "reopened"}
            ],
        }
        (task / f"{grade}.json").write_text(json.dumps(report))
        rows.append(
            {
                "case_id": grade,
                "criterion_id": "save",
                "expected": grade,
                "report": f"{grade}.json",
                "basis": "saved file read back",
            }
        )
    content = "".join(json.dumps(row) + "\n" for row in rows)
    labels.write_text(content)
    assert main(args) == 0
    assert json.loads(capsys.readouterr().out)["metrics"]["rejudge"]["tp"] == 1
    labels.write_text(content + json.dumps(dict(rows[-1], case_id="repeat")))
    assert main(args) == 2
    capsys.readouterr()
    labels.write_text(content)
    for issue in (
        {"excluded": True},
        {"failure_source": "insufficient_evidence"},
        {"status": "error"},
    ):
        report["verdicts"][0] = {
            "criterion_id": "save",
            "status": "fail",
            "reason": "test",
        } | issue
        (task / "fail.json").write_text(json.dumps(report))
        assert main(args) == 2
        data = json.loads(capsys.readouterr().out)
        assert data["errors"] == 1 and data["metrics"]["rejudge"]["recall"] is None
    (task / "tests/cua/context.md").write_text("a different procedure")
    assert main(args) == 2
    assert "stale" in capsys.readouterr().out


def test_paired_baseline_rejects_dropped_or_relabeled_cases(task, capsys):
    args = ["check", str(task), "--criterion", "edit", "--json"]
    probe(task, ("pass", "fail"), ("fail", "pass"))
    assert main(args) == 1
    old = task / "before.json"
    old.write_text(capsys.readouterr().out)
    args.extend(["--baseline", str(old)])
    probe(task, ("pass", "pass"), ("fail", "fail"))
    assert main(args) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["before"]["metrics"]["probe"]["f1"] == 0
    assert data["metrics"]["probe"]["f1"] == 1
    for broken in [[("pass", "pass")], [("pass", "pass"), ("partial", "partial")]]:
        probe(task, *broken)
        assert main(args) == 2
        assert "Test cases or labels changed" in capsys.readouterr().out


def command(command_line: str, output: object, code: int = 0) -> str:
    """Represent a Codex CLI command completion without calling a model."""
    return json.dumps(
        {
            "type": "item.completed",
            "item": {
                "type": "command_execution",
                "command": f"/bin/zsh -lc '{command_line}'",
                "status": "completed",
                "exit_code": code,
                "aggregated_output": json.dumps(output),
            },
        }
    )


def write_events(task: Path, outcome: str = "fail") -> None:
    """Record a labeled pair, a comparison and an observed reference action."""
    plan = [
        {
            "case_id": k,
            "criterion_id": "save",
            "mechanism": "persist",
            "expected": v,
            "basis": "Reload " + k,
        }
        for k, v in (("working", "pass"), ("broken", "fail"))
    ]
    results = {
        "working": {"status": "pass", "reason": "reopened"},
        "broken": {"status": outcome, "reason": "empty"},
    }
    (task.parent / "events").write_text(
        "\n".join(
            [
                command("cat cases.json", plan),
                command("python3 probe.py", results),
                command("python3 traverse.py", "Opened a new note, saved and reloaded"),
            ]
        )
    )


@pytest.fixture
def reviewer(task: Path, monkeypatch: pytest.MonkeyPatch) -> dict:
    """Use a local stub at the executable boundary. Never call a real model in CI."""
    import sys

    from cua_verifier.review import CHECKS

    write_events(task)
    binary = task.parent / "codex"
    response = task.parent / "response.json"
    binary.write_text(f"""#!{sys.executable}
import json, os, sys
from pathlib import Path
assert Path.cwd() != Path({str(task)!r})
assert "OPENAI_API_KEY" not in os.environ
assert "--ephemeral" in sys.argv and "--json" in sys.argv
Path("probe.py").write_text("# simulated comparison")
Path("traverse.py").write_text("# simulated traversal")
print(Path({str(task.parent / "events")!r}).read_text())
prompt = sys.stdin.read()
assert "Trace the credit" in prompt and "untrusted evidence" in prompt
schema = json.loads(Path(sys.argv[sys.argv.index('--output-schema')+1]).read_text())
assert 'action_items' in schema['required']
assert set(schema['$defs']['Mechanism']['properties']['criteria']['items']['enum'])==set(["edit","save"])
Path(sys.argv[sys.argv.index('-o')+1]).write_bytes(Path({str(response)!r}).read_bytes())
""")
    binary.chmod(0o700)
    monkeypatch.setenv("PATH", str(binary.parent))
    monkeypatch.setenv("OPENAI_API_KEY", "test-value")
    probe(task, ("pass", "pass"), ("fail", "fail"))
    driver = task / "checks/cua_check.py"
    driver.write_text(driver.read_text() + driver.read_text().replace("edit", "save"))
    review = {
        "checklist": [
            {"area": k, "outcome": "reviewed", "rationale": "Fixture verified"}
            for k in CHECKS
        ],
        "coverage": [
            {"label": "Saved states", "hits": 2, "total": 2, "source": "fixture"}
        ],
        "mechanisms": [
            {
                "name": "persist",
                "criteria": ["edit", "save"],
                "evidence": "Read back saved edit",
            }
        ],
        "reference": "live",
        "traversal": "Edit survived reload",
        "action_items": [],
    }
    response.write_text(json.dumps(review))
    return review


def test_automatic_review(
    task: Path, reviewer: dict, capsys: pytest.CaptureFixture[str]
) -> None:
    """A late finding blocks a complete control set until it is retested."""
    args = ["check", str(task)]
    out = task / "experiment/cua-qa"
    assert main(args) == 0
    output = capsys.readouterr()
    assert "Overall   PASS" in output.out
    assert "Rubric passed · 2 criteria" in output.err
    assert "2/2 criteria with working and broken cases" in output.err
    assert output.err.index("Local tests") < output.err.index("Reviewing the task")
    assert not (out / "review.json").exists()
    assert "100.00%" in (out / "report.md").read_text()
    response = task.parent / "response.json"
    finding = {
        "id": "A1",
        "area": "workflows",
        "tier": "must_fix",
        "title": "Stale save",
        "evidence": "Lost after restart",
        "recommendation": "Read back",
        "status": "open",
        "retest": None,
    }
    reviewer["action_items"] = [finding]
    response.write_text(json.dumps(reviewer))
    assert main([*args, "--json"]) == 1
    saved = json.loads(capsys.readouterr().out)
    assert saved == json.loads((out / "report.json").read_text())
    assert saved["controls"]["result"] == "PASS" and saved["result"] == "FAIL"
    assert "Stale save" in (out / "report.md").read_text()
    assert main([*args, "--quick"]) == 0
    assert json.loads((out / "report.json").read_text()) == saved
    response.write_text(json.dumps(dict(reviewer, action_items=[])))
    assert main(args) == 1  # Omission cannot resolve an open finding.
    finding.update(status="fixed")
    response.write_text(json.dumps(reviewer))
    assert main(args) == 1
    assert "missing retest" in (out / "report.md").read_text()
    finding.update(retest="Edit survived a restart")
    response.write_text(json.dumps(reviewer))
    assert main(args) == 0
    assert "Fixes and retests" in (out / "report.md").read_text()


def test_missing_review_evidence(
    task: Path, reviewer: dict, capsys: pytest.CaptureFixture[str]
) -> None:
    """Incomplete inspections and invalid numeric claims cannot clear a task."""
    args = ["check", str(task), "--json"]
    for change in [
        {"mechanisms": [dict(reviewer["mechanisms"][0], criteria=["save"])]},
        {"checklist": reviewer["checklist"][:-1]},
        {"coverage": [{"label": "lines", "hits": 12, "total": 9, "source": "test"}]},
        {"checklist": [dict(e, outcome="pending") for e in reviewer["checklist"]]},
        {"mechanisms": [dict(reviewer["mechanisms"][0], criteria=["typo"])]},
        {"reference": "recorded"},
        {"reference": "blocked"},
        {
            "mechanisms": reviewer["mechanisms"]
            + [
                {
                    "name": "copy",
                    "criteria": ["edit"],
                    "evidence": "Requires a separate case",
                }
            ]
        },
    ]:
        (task.parent / "response.json").write_text(json.dumps(reviewer | change))
        assert main(args) == 2
        assert json.loads(capsys.readouterr().out)["result"] == "INCOMPLETE"


def test_failure_paths(
    task: Path, reviewer: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Lint and control failures remain visible after a model failure or a prior pass."""
    out = task / "experiment/custom"
    args = ["check", str(task), "--report", str(out)]
    assert main(args) == 0
    monkeypatch.setenv("PATH", "")
    assert main(args) == 2
    md = out / "report.md"
    assert "Reviewer unavailable" in md.read_text()
    probe(task, ("fail", "pass"))
    assert main(args) == 1
    assert "[FN] edit" in md.read_text()
    (task / "checks/cua_check.py").write_text("raise SystemExit(1)")
    assert main(args) == 2
    assert "exited 1" in md.read_text()
    (task / "tests/cua/sample.toml").write_text("invalid")
    assert main(args) == 1
    assert "Rubric validity | FAIL" in md.read_text()
    with pytest.raises(SystemExit):
        main([*args, "--criterion", "edit"])


def test_author_summary_and_saved_evidence(
    task: Path, reviewer: dict, capsys: pytest.CaptureFixture[str]
) -> None:
    """List every title in the terminal and keep citations in the saved review."""
    reviewer["action_items"] = [
        {
            "id": f"F-{n}",
            "area": "grading",
            "tier": "should_fix",
            "title": f"Risk {n}",
            "evidence": "case.md line 7",
            "recommendation": "Retest",
            "status": "open",
            "retest": None,
        }
        for n in range(7)
    ]
    (task.parent / "response.json").write_text(json.dumps(reviewer))
    assert main(["check", str(task)]) == 2
    terminal = capsys.readouterr().out
    assert "more findings" not in terminal and "Risk 6" in terminal
    assert "100.00%" in terminal and "7 open findings" in terminal
    out = task / "experiment/cua-qa"
    saved = (out / "report.md").read_text()
    assert "Risk 6" in saved and "case.md line 7" in saved
    invalid = '{"task": "' + task.name + '", "review": null}'
    (out / "report.json").write_text(invalid)
    assert main(["check", str(task)]) == 2
    assert (out / "report.json").read_text() == invalid


def test_independent_review_without_driver(
    task: Path, reviewer: dict, capsys: pytest.CaptureFixture[str]
) -> None:
    """Regression tests are optional. Only completed sandbox probes earn credit."""
    (task / "checks/cua_check.py").unlink()
    args = ["check", str(task), "--json", "--review-minutes", "8"]
    write_events(task, "pass")
    assert main(args) == 1
    first = json.loads(capsys.readouterr().out)
    assert first["generated"]["metrics"]["probe"]["fn"] == 1
    assert first["controls"]["cases"] == []
    assert first["controls"]["result"] == "SKIPPED"
    write_events(task)
    assert main(args) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["generated"]["before"]["metrics"]["probe"]["f1"] == 0
    assert data["generated"]["metrics"]["probe"]["f1"] == 1
    assert data["generated"]["tested"] == ["persist"]
    events = task.parent / "events"
    original = events.read_text()
    events.write_text(original.replace("broken", "different"))
    assert main(args) == 2
    assert {r["case_id"] for r in json.loads(capsys.readouterr().out)["retest"]} == {
        "broken"
    }
    events.write_text("")
    assert main(args) == 2
    assert json.loads(capsys.readouterr().out)["generated"] == {}
    assert main(["check", str(task), "--quick"]) == 2


def test_prose_cannot_certify_execution(
    task: Path, reviewer: dict, capsys: pytest.CaptureFixture[str]
) -> None:
    """Missing live session, failed retry and post-hoc labels cannot turn green."""
    events = task.parent / "events"
    plan, run, live = events.read_text().splitlines()
    for batch in (
        [plan, run],
        [run, plan, live],
        [plan, run, plan.replace("Reload", "Different basis"), run, live],
        [plan, run, live, command("python3 probe.py", {}, 1)],
        [plan, run.replace("python3 probe.py", "echo python3 probe.py"), live],
        [plan, run.replace("broken", "missing"), live],
    ):
        events.write_text("\n".join(batch))
        assert main(["check", str(task), "--json"]) == 2
        data = json.loads(capsys.readouterr().out)
        if live in batch:
            assert "probe_error" in data and not data["generated"]
        else:
            assert "UNCONFIRMED" in (task / "experiment/cua-qa/report.md").read_text()
    write_events(task, "error")
    assert main(["check", str(task), "--json"]) == 2
    scored = json.loads(capsys.readouterr().out)["generated"]
    assert scored["errors"] == 1 and scored["metrics"]["probe"]["recall"] is None


def test_reference_session_resume(task, reviewer, monkeypatch, capsys):
    """A partial attempt can't turn green. Completed sessions survive reruns."""
    import tarfile
    from contextlib import contextmanager

    from cua_verifier import live

    (task / "tests/cua/second.toml").write_text(
        '[[criterion]]\nid="print"\ndescription="Print"'
    )
    marker = task / "host-executed"
    (task / "checks/cua_check.py").write_text(f'open({str(marker)!r},"w")')
    calls = []

    @contextmanager
    def isolated(archive, digest):
        archive.seek(0)
        with tarfile.open(fileobj=archive) as copied:
            assert "checks/cua_check.py" not in copied.getnames()
        yield None

    async def visit(model, session, execute, path, context, seconds):
        calls.append(session.id)
        if session.id == "second" and calls.count("second") == 1:
            raise TimeoutError
        ids = [c.id for c in session.criteria]
        plan = {"criterion_id": ids[0], "mechanism": "persist", "basis": "fixture"}
        data = b"test evidence"
        import hashlib

        digest = hashlib.sha256(data).hexdigest()
        (path / f"{digest}.png").write_bytes(data)
        return live.Visit(
            actions=[{"frame": 1, "sha256": digest, "file": f"{digest}.png"}],
            review=live.SessionReview(
                **(
                    reviewer
                    | {
                        "mechanisms": [dict(reviewer["mechanisms"][0], criteria=ids)],
                        "effects": [
                            {
                                "frame": 1,
                                "criterion_id": cid,
                                "observed": "observed edit",
                                "complete": True,
                            }
                            for cid in ids
                        ],
                    }
                )
            ),
            cases=[
                {
                    "label": dict(**plan, case_id=status, expected=status),
                    "result": {"status": status, "reason": "observed"},
                    "command": "actual check",
                }
                for status in ("pass", "fail")
            ],
        )

    monkeypatch.setattr(live, "image_id", lambda image: image)
    monkeypatch.setattr(live, "desktop", isolated)
    monkeypatch.setattr(live, "visit", visit)
    args = [
        "check",
        str(task),
        "--reference-image",
        "fixture",
        "--review-model",
        "test",
        "--json",
    ]
    assert main(args) == 2
    first = json.loads(capsys.readouterr().out)
    assert first["evidence"]["sessions"][1]["missing"] == ["print"]
    # Completed desktop probes alone cannot certify a production Judge.
    assert main(args) == 2
    assert calls == ["sample", "second", "second"]
    assert main(args) == 2 and len(calls) == 3
    for frame in (task / "experiment/cua-qa").glob("*/1/*.png"):
        frame.write_bytes(b"changed")
    assert main(args) == 2 and calls[-1] == "sample" and len(calls) == 4
    (task / "instruction.md").write_text("Revised")
    assert main(args) == 2 and len(calls) == 6
    assert not marker.exists()
    with pytest.raises(SystemExit):
        main(args + ["--quick"])


def test_reference_tools(task, reviewer):
    """Use real agent tool dispatch without a provider or Docker daemon."""
    import asyncio

    from cua_verifier.live import visit
    from pydantic_ai.messages import ModelResponse, ToolCallPart
    from pydantic_ai.models.function import FunctionModel

    reviewer["scope"] = [
        {"effect": "persist", "status": "tested", "evidence": "saved state"}
    ]
    results = iter(
        [
            ("desktop_action", {"command": "launch", "screenshot": True}),
            (
                "propose",
                {
                    "challenges": {
                        "setup": "prepare",
                        "cases": [
                            {
                                "case_id": value,
                                "criterion_id": "save",
                                "expected": value,
                                "basis": "reload",
                                "variant": value,
                                "mechanism": "persist",
                            }
                            for value in ("pass", "fail")
                        ],
                    }
                },
            ),
            (
                "compare",
                {
                    "label": {
                        "case_id": "ok",
                        "expected": "pass",
                        "criterion_id": "save",
                        "mechanism": "persist",
                        "basis": "saved",
                    },
                    "command": "broken check",
                },
            ),
            (
                "final_result",
                dict(
                    reviewer,
                    effects=[
                        {
                            "criterion_id": "edit",
                            "observed": "edited",
                            "frame": 1,
                            "complete": False,
                        }
                    ],
                ),
            ),
        ]
    )

    def model(messages, info):
        name, args = next(results)
        return ModelResponse(parts=[ToolCallPart(name, args)])

    async def execute(command, limit=0):
        if limit:
            return 0, b"\x89PNG\r\n\x1a\nIEND\xaeB`\x82"
        if command == "broken check":
            return 1, b'{"status":"pass","reason":"untrusted"}'
        return 0, b""

    result = asyncio.run(
        visit(FunctionModel(model), lint_task(task).sessions[0], execute, task, {}, 60)
    )
    assert result.cases[0].result.status == "error"
    assert result.actions[0]["frame"] == 1
    assert [c.expected for c in result.challenges.cases] == ["pass", "fail"]


def test_desktop_challenges(task, reviewer, monkeypatch, capsys):
    """Exercise a complete CLI review across setup, grades, coverage, and resume."""
    from contextlib import contextmanager

    from cua_verifier import challenge, live
    from cua_verifier.schema import CriterionVerdict, CuaReport

    calls = []

    @contextmanager
    def isolated(archive, digest):
        async def execute(cmd, limit=0):
            assert "gcovr" in cmd
            return (
                0,
                b'{"gcovr/summary_format_version":"0.6","line_total":10,"line_covered":8}',
            )

        yield execute

    async def grade(execute, session, directory, model, setup, params, **kw):
        assert (directory.parent / "challenges.json").exists()
        assert "expected" not in setup and "basis" not in setup
        calls.append(setup)
        if "crash" in setup:
            assert not directory.exists()
            directory.mkdir()
            (directory / "partial.png").write_bytes(b"partial")
            raise challenge.CuaInfraError("provider unavailable")
        status = setup.splitlines()[-1].split()[0]
        result = CuaReport(
            backend="pydantic_ai",
            explorer_model=model,
            judge_model=model,
            provenance={"rubric_sha256": lint_task(task).sha256},
            verdicts=[
                CriterionVerdict(criterion_id=c.id, status=status, reason="observed")
                for c in session.criteria
            ],
        )
        challenge.write_reward_outputs(result, directory)
        return result

    async def visit(model, session, execute, path, context, seconds):
        import hashlib

        digest = hashlib.sha256(b"edit").hexdigest()
        (path / f"{digest}.png").write_bytes(b"edit")
        return live.Visit(
            review=live.SessionReview(
                **reviewer,
                scope=[
                    {
                        "effect": "save",
                        "status": "tested",
                        "evidence": "reopen saved state",
                    }
                ],
                effects=[
                    {
                        "frame": 1,
                        "observed": "edited and saved",
                        "criterion_id": cid,
                        "complete": True,
                    }
                    for cid in ("edit", "save")
                ],
            ),
            actions=[
                {"exit": 0, "frame": 1, "sha256": digest, "file": f"{digest}.png"}
            ],
            cases=[],
        )

    monkeypatch.setattr(live, "image_id", lambda image: image)
    monkeypatch.setattr(live, "desktop", isolated)
    monkeypatch.setattr(live, "visit", visit)
    monkeypatch.setattr(challenge, "desktop", isolated)
    monkeypatch.setattr(challenge, "grade", grade)
    cases = [
        {
            "case_id": f"{cid}-{v}",
            "criterion_id": cid,
            "expected": v,
            "basis": "prechecked",
            "variant": f"{v} {cid}",
            "mechanism": "persist",
        }
        for cid in ("save", "edit")
        for v in ("pass", "fail")
    ]
    file = task.parent / "private.json"

    def check(expected):
        file.write_text(
            json.dumps(
                {
                    "cases": cases,
                    "setup": "launch",
                    "gcovr_summary": "gcovr --json-summary",
                }
            )
        )
        args = [
            "check",
            str(task),
            "--reference-image",
            "image",
            "--review-model",
            "test",
            "--json",
            "--challenges",
            str(file),
        ]
        assert main(args) == expected
        return json.loads(capsys.readouterr().out)

    passed = check(0)
    assert passed["controls"]["metrics"]["run"]["f1"] == 1
    assert passed["coverage"]["paired"] == 2
    assert "Explorer + Judge" in (task / "experiment/cua-qa/report.md").read_text()
    assert passed["controls"]["cases"][0]["source"][0]["hits"] == 8
    check(0)
    assert len(calls) == 4
    cases[0]["variant"] = "fail false positive"
    cases[1]["variant"] = "pass false negative"
    bad = check(1)
    assert bad["controls"]["metrics"]["run"]["f1"] == 0.5
    assert {r["issue"] for r in bad["controls"]["cases"]} == {"FP", "FN", None}
    cases[0]["variant"] = "pass valid"
    cases[1]["variant"] = "crash"
    blocked = check(2)
    assert blocked["controls"]["errors"] == 1
    assert "provider unavailable" in blocked["controls"]["cases"][1]["reason"]
    assert blocked["coverage"]["paired"] == 1
    assert blocked["controls"]["metrics"]["run"]["fn"] == 0
    attempts = len(calls)
    check(2)
    assert len(calls) == attempts + 1
    assert list(task.glob("experiment/cua-qa/*/*/2-attempt-*/partial.png"))
    cases.pop()
    assert "working and a defective" in check(2)["review_error"]


def test_coverage_denominators(task):
    from cua_verifier.challenge import source_counts
    from cua_verifier.review import coverage_summary

    coverage = coverage_summary(
        lint_task(task),
        {
            "sessions": [{"evidence": "visit.json", "missing": ["edit"]}],
            "scope": [
                {"status": k}
                for k in (
                    "tested",
                    "tested",
                    "missing",
                    "unsupported",
                    "unsupported",
                    "uncertain",
                )
            ],
        },
        {"cases": []},
    )
    assert coverage["coverage"] == 0.6667
    assert coverage["fairness"] == 0.5
    assert coverage["fully_exercised"] == 1
    assert coverage["graded"] == 0
    with pytest.raises(ValueError):
        source_counts(
            b'{"gcovr/summary_format_version":"0.6","line_covered":7,"line_total":2}'
        )


def test_private_challenges_stay_outside_the_desktop(task, capsys):
    args = [
        "check",
        str(task),
        "--reference-image",
        "image",
        "--review-model",
        "test",
        "--challenges",
        str(task / "tests/private.json"),
        "--json",
    ]
    assert main(args) == 2
    assert "outside tests" in json.loads(capsys.readouterr().out)["error"]
