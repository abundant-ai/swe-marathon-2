"""Offline tests for collecting, reviewing and comparing CUA Judge inputs."""

import io
import json
import subprocess
import tarfile
from hashlib import sha256
from pathlib import Path
from typing import Any

import pytest
from cua_verifier import CriterionVerdict, CuaReport, SessionEvidence
from cua_verifier.schema import lint_task

from cua.calibration.__main__ import main
from cua.calibration.compare import compare
from cua.calibration.oddish import unpack


@pytest.fixture
def trial(tmp_path: Path) -> Path:
    """A saved trial where the Explorer captured a frame the Judge did not see."""
    gui = tmp_path / "tests/cua"
    gui.mkdir(parents=True)
    (gui / "save.toml").write_text(
        '[[criterion]]\nid="save"\ndescription="Save changes"'
    )
    attempt = tmp_path / "cua_traces/editor/run_1"
    (attempt / "shots").mkdir(parents=True)
    for frame in ("initial.png", "extra.png", "shots/check.png"):
        (attempt / frame).write_bytes(frame.encode())
    evidence = SessionEvidence(
        session_id="editor",
        criterion_ids=["save"],
        screenshots=["initial.png", "extra.png", "pruned.png"],
        named_shots={"save": ["shots/check.png"]},
    )
    (attempt / "evidence.json").write_text(evidence.model_dump_json())
    report = CuaReport(
        backend="test",
        explorer_model="stub",
        provenance={
            "rubric_sha256": sha256(
                lint_task(tmp_path).model_dump_json().encode()
            ).hexdigest()[:12],
            "include_explorer_report": "false",
        },
        verdicts=[
            CriterionVerdict(
                criterion_id="save",
                status="fail",
                reason="hidden grade",
                artifacts_dir="/remote/editor/run_1",
                shots_judged=["initial.png"],
            )
        ],
    )
    (tmp_path / "reward-details.json").write_text(report.model_dump_json())
    (tmp_path / "trial.json").write_text(
        json.dumps(
            {
                "task_id": "t",
                "task_version_id": "t-v1",
                "task_content_hash": "hash",
                "trial_id": "t-1",
                "attempt": 1,
                "source": "solver",
                "split": "train",
            }
        )
    )
    return tmp_path


def test_review_replay_and_compare(
    trial: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Pin the actual images delivered to the Judge. Never ship labels or original reasons."""

    def predict(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        """Stand in only for the CLI inference process. Validate its input and fill its schema."""
        images = [
            Path(cmd[i + 1]).read_bytes() for i, arg in enumerate(cmd) if arg == "-i"
        ]
        assert images == expected_images
        assert (
            "hidden grade" not in kwargs["input"]
            and "human review" not in kwargs["input"]
        )
        answer = {
            "passed": True,
            "failure_source": "none",
            "reason": "ok",
            "observed_before": "a",
            "observed_after": "b",
            "persistence_checked": False,
        }
        Path(cmd[cmd.index("-o") + 1]).write_text(json.dumps(answer))
        return subprocess.CompletedProcess(cmd, 0)

    output = trial / "review"
    main(["review", str(trial), "--selection", "available", "--out", str(output)])
    page = (output / "blind/001.md").read_text()
    assert (
        page.count("[Frame ") == 3
        and "hidden grade" not in page
        and "check.png" not in page
    )
    labels = output / "labels.jsonl"
    template = json.loads(labels.read_text())
    assert template["expected"] is None
    baseline = trial / "baseline"
    main(["run", str(trial), "--out", str(baseline)])
    assert compare([baseline], labels)["summaries"][0]["labeled"] == 0
    labels.write_text(
        json.dumps(template | {"expected": "pass", "basis": "human review"})
    )
    monkeypatch.setattr(subprocess, "run", predict)
    for arm, expected_images in [
        ("recorded", [b"initial.png"]),
        ("named", [b"initial.png", b"shots/check.png"]),
        ("available", [b"initial.png", b"extra.png", b"shots/check.png"]),
    ]:
        result = trial / arm
        main(
            [
                "run",
                str(trial),
                "--selection",
                arm,
                "--judge-model",
                "codex:test",
                "--out",
                str(result),
            ]
        )
        before, after = compare([baseline, result], labels)["summaries"]
        assert before["fp"] == after["tn"] == 1
        assert after["f1"] is None
    (trial / "cua_traces/editor/run_1/extra.png").write_bytes(b"changed")
    main(["run", str(trial), "--out", str(trial / "edited")])
    with pytest.raises(ValueError, match="Case sets"):
        compare([baseline, trial / "edited"], labels)


def test_codex_timeout(
    trial: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Retry a stalled request once and leave no predictions if both attempts fail."""
    calls = 0

    def timeout(cmd: list[str], **kwargs: Any) -> None:
        """Simulate a timeout without waiting for an actual Codex process."""
        nonlocal calls
        calls += 1
        raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])

    monkeypatch.setattr(subprocess, "run", timeout)
    out = trial / "predictions"
    with pytest.raises(SystemExit) as error:
        main(["run", str(trial), "--judge-model", "codex:test", "--out", str(out)])
    assert error.value.code == 2 and calls == 2 and not out.exists()
    message = capsys.readouterr().err
    assert "save: ModelTimeoutError" in message and "--output-schema" not in message


def test_family_split(trial: Path) -> None:
    """Reject related trials on opposite sides, even under different Oddish IDs."""
    baseline = trial / "baseline"
    main(["run", str(trial), "--out", str(baseline)])
    row = json.loads(baseline.read_text())
    assert compare([baseline], None)["summaries"][0]["family"] == "t"
    control = row | {
        "case_id": "control",
        "task_id": "t-mutant",
        "family": "t",
        "source": "defect",
        "trial_id": "t-mutant-1",
        "split": "heldout",
    }
    with baseline.open("a") as f:
        f.write(json.dumps(control) + "\n")
    with pytest.raises(ValueError, match="multiple splits"):
        compare([baseline], None)
    control["family"] = "another-app"
    baseline.write_text(json.dumps(row) + "\n" + json.dumps(control))
    assert len(compare([baseline], None)["summaries"]) == 2


def test_compare(tmp_path: Path) -> None:
    """Partial credit counts as a defect. Keep pending and infrastructure errors distinct."""
    runs, labels = tmp_path / "runs", tmp_path / "labels"
    rows = [
        {
            "case_id": str(i),
            "criterion_id": str(i),
            "task_id": "t",
            "split": "train",
            "source": "solver",
            "trial_id": "t-1",
            "reason": "why",
            "failure_source": "insufficient_evidence" if not i else "none",
            "shots_judged": [],
            "status": s,
        }
        for i, s in enumerate(["partial", "pass", "pass", "fail", "fail"])
    ]
    runs.write_text("".join(json.dumps(r) + "\n" for r in rows))
    labels.write_text(
        "".join(
            json.dumps(r | {"expected": s, "basis": "control"}) + "\n"
            for r, s in zip(
                rows, ["fail", "partial", "pass", "pass", None], strict=True
            )
        )
    )
    scores = compare([runs], labels)["summaries"][0]
    assert scores["tp"] == scores["fn"] == scores["tn"] == scores["fp"] == 1
    assert (
        scores["labeled"] == 4
        and scores["f1"] == 0.5
        and scores["status_accuracy"] == 0.25
    )
    assert scores["insufficient_evidence_rate"] == 0.2
    runs.write_text(runs.read_text() + runs.read_text())
    with pytest.raises(ValueError, match="duplicate"):
        compare([runs], labels)


def test_archive(tmp_path: Path) -> None:
    """A packed trial cannot write unrelated files or follow links."""
    archive = tmp_path / "sessions.tgz"
    with tarfile.open(archive, "w:gz") as tar:
        for path in ["cua_traces/../x/skip.png", "cua_traces/s/a/evidence.json"]:
            member = tarfile.TarInfo(path)
            member.size = 2
            tar.addfile(member, io.BytesIO(b"{}"))
        link = tarfile.TarInfo("cua_traces/s/a/linked.png")
        link.type = tarfile.SYMTYPE
        link.linkname = "/other"
        tar.addfile(link)
    with pytest.raises(ValueError, match="Unsafe"):
        unpack(archive, tmp_path)
    assert (tmp_path / "cua_traces/s/a/evidence.json").read_bytes() == b"{}"
    assert not (tmp_path / "x").exists()
