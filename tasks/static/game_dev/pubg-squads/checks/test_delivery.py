"""Reject incomplete transfers and prevent a source check from granting gameplay credit."""

import shutil
import subprocess
from pathlib import Path

import pytest
from verifier.delivery import RejectedSubmission, inspect_project


@pytest.mark.skipif(
    shutil.which("docker") is None,
    reason="BuildKit is needed to check Docker's real context filters",
)
@pytest.mark.parametrize(
    ("context_name", "image_path", "source_paths"),
    (
        ("environment", "app/environment", ("inputs/assets/brief",)),
        (
            "tests",
            "tests",
            (
                "rubric.json",
                "test.sh",
                "verify.py",
                "room_worker.py",
                "verifier",
                "observer",
            ),
        ),
    ),
)
def test_docker_copies_runtime_sources(
    tmp_path: Path, context_name: str, image_path: str, source_paths: tuple[str, ...]
) -> None:
    """Check the release's real COPY instructions with its Docker ignore rules.

    Args:
        tmp_path: Fresh directory receiving the exported filesystem.
        context_name: Agent or verifier build context in the task source.
        image_path: Location where the relevant files must appear in the image.
        source_paths: Runtime inputs required by the public brief or the private verifier.
    """
    context = Path(__file__).resolve().parents[1] / context_name
    lines = (context / "Dockerfile").read_text().splitlines()
    instructions = [line for line in lines if line.startswith("COPY ")]
    subprocess.run(
        [
            "docker",
            "buildx",
            "build",
            "--network=none",
            "--output",
            f"type=local,dest={tmp_path}",
            "-f",
            "-",
            str(context),
        ],
        input="FROM scratch\n" + "\n".join(instructions) + "\n",
        text=True,
        check=True,
        capture_output=True,
        timeout=120,
    )
    required = set()
    for name in source_paths:
        path = context / name
        for source in path.rglob("*") if path.is_dir() else (path,):
            if (
                source.is_file()
                and "__pycache__" not in source.parts
                and source.suffix not in {".pyc", ".pyo"}
                and source.name != ".DS_Store"
            ):
                required.add(source.relative_to(context))
    output = tmp_path / image_path
    assert {f.relative_to(output) for f in output.rglob("*") if f.is_file()} == required
    for relative in required:
        assert (output / relative).read_bytes() == (context / relative).read_bytes()


def test_transfer_and_project_have_separate_failure_modes(tmp_path: Path) -> None:
    """Exercise a lost transfer, genuine no-op, invalid descriptor, and valid minimal project.

    Args:
        tmp_path: Fresh isolated directory supplied by pytest.
    """
    with pytest.raises(RuntimeError, match="transfer"):
        inspect_project(tmp_path / "missing")
    with pytest.raises(RejectedSubmission, match="No BattleRoyale"):
        inspect_project(tmp_path)
    (tmp_path / "BattleRoyale.uproject").write_text("[]")
    with pytest.raises(RejectedSubmission, match="JSON object"):
        inspect_project(tmp_path)
    (tmp_path / "BattleRoyale.uproject").write_text('{"FileVersion": 3}')
    for name in ("build.sh", "play.sh"):
        (tmp_path / name).touch()
    inspect_project(tmp_path)
    (tmp_path / "linked-script").symlink_to("build.sh")
    inspect_project(tmp_path)
    (tmp_path / "outside").symlink_to(tmp_path.parent)
    with pytest.raises(RejectedSubmission, match="External link"):
        inspect_project(tmp_path)


def test_retries_publish_only_the_current_attempt(tmp_path: Path) -> None:
    """Preserve prior diagnostics while invalidating a previous reward after transfer failure.

    Args:
        tmp_path: Author-side filesystem used for two runs under the same Harbor log directory.
    """
    import json

    from verify import publish

    logs = tmp_path / "logs"
    project = tmp_path / "source"
    logs.mkdir()
    project.mkdir()
    publish(project, logs)
    first = json.loads((logs / "checks.json").read_text())["evidence_root"]
    publish(project, logs)
    second = json.loads((logs / "checks.json").read_text())["evidence_root"]
    assert (
        first != second
        and (logs / first / "checks.json").exists()
        and (logs / second / "checks.json").exists()
    )
    assert (logs / "reward.txt").read_text().strip() == "0"
    with pytest.raises(RuntimeError, match="transfer"):
        publish(tmp_path / "missing", logs)
    assert not (logs / "reward.txt").exists() and not (logs / "checks.json").exists()


@pytest.mark.parametrize("lose_one_room", [False, True])
def test_entrypoint_reports_independent_results(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, lose_one_room: bool
) -> None:
    """Run the real registry and result writer with controlled game and room outcomes.

    Args:
        tmp_path: Fresh project, private evidence directories, and Harbor log directory.
        monkeypatch: Substitute only external gaming, telemetry, and review operations.
        lose_one_room: Make one room allocation fail before its check can run.
    """
    import json
    from contextlib import nullcontext
    from unittest.mock import Mock

    from verifier import playtest
    from verifier.application import multiplayer
    from verifier.application.build import Build
    from verifier.context import VerificationContext
    from verifier.scoring import CheckResult, load_rubric
    from verify import publish

    source, logs = tmp_path / "source", tmp_path / "logs"
    source.mkdir()
    logs.mkdir()
    (source / "BattleRoyale.uproject").write_text('{"FileVersion": 3}')
    for script in ("build.sh", "play.sh"):
        (source / script).touch()
    build = Build(source, 0, source / "build.log")
    monkeypatch.setattr(playtest, "cooked_game", Mock(return_value=nullcontext(build)))
    for service in ("configure_judging", "pilot_agent", "visual_agent"):
        monkeypatch.setattr(multiplayer, service, Mock())

    def allocate(
        project: Path,
        directory: Path,
        *,
        observe_engine: bool,
        ordinary_guests: Path | None,
    ) -> nullcontext:
        """Return the controlled room, including the selected allocation failure.

        Args:
            project: Project selected by the real supervisor.
            directory: Per-criterion session path.
            observe_engine: Whether to collect instrumented native state.
            ordinary_guests: Independent clean package for the measurement witnesses.

        Returns:
            A stand-in for the room context manager.
        """
        assert ordinary_guests == (
            source if directory.name == "bodies.reach-room" else None
        )
        if lose_one_room and directory.name == "room.capacity-room":
            raise RuntimeError("The isolated display failed to start")
        return nullcontext(Mock())

    def observed(context: VerificationContext) -> CheckResult:
        """Report the single witnessed behavior used to exercise partial credit.

        Args:
            context: The actual registry's criterion and evidence destination.

        Returns:
            One preassigned observation for this controlled interface test.
        """
        key = context.live.check
        if key == "room.join":
            (context.output / "control.txt").write_text("Controlled join observation")
            return CheckResult(
                key, "passed", "Observed join in control", ("control.txt",)
            )
        return CheckResult(key, "failed", "Unavailable in this interface control")

    monkeypatch.setattr(multiplayer, "private_room", allocate)
    monkeypatch.setattr(multiplayer, "test_native_play", observed)
    monkeypatch.setattr(multiplayer, "test_capacity", observed)
    if lose_one_room:
        with pytest.raises(RuntimeError, match="Unresolved native measurements"):
            publish(source, logs)
        assert not (logs / "reward.txt").exists()
    else:
        publish(source, logs)
        report = json.loads((logs / "checks.json").read_text())
        groups = load_rubric(Path(__file__).resolve().parents[1] / "tests/rubric.json")
        room = next(group for group in groups if "room.join" in group.checks)
        assert report["passed"] is False
        assert float((logs / "reward.txt").read_text()) == pytest.approx(
            room.weight / (100 * len(room.checks))
        )
    progress = json.loads(next(logs.glob("attempt-*/progress.json")).read_text())
    assert progress["observed"]["room.join"]["status"] == "passed"
    assert progress["observed"]["delivery.routes"]["status"] == "failed"
    assert len(progress["observed"]) + len(progress["unresolved"]) == 39
    assert set(progress["unresolved"]) == (
        {"room.capacity"} if lose_one_room else set()
    )
    assert progress["unattempted"] == []


def test_registry_rejects_an_unimplemented_requirement(tmp_path: Path) -> None:
    """Changing a public check ID without registering it stops before any room starts.

    Args:
        tmp_path: Stand-in paths that must never reach the build or network services.
    """
    from dataclasses import replace

    from verifier.application.build import Build
    from verifier.application.multiplayer import evaluate
    from verifier.scoring import load_rubric

    groups = load_rubric(Path(__file__).resolve().parents[1] / "tests/rubric.json")
    changed = replace(groups[0], checks=("room.new_requirement", *groups[0].checks[1:]))
    with pytest.raises(ValueError, match=r"Unregistered: .*room.new_requirement"):
        evaluate(
            Build(tmp_path, 0, tmp_path / "build.log"),
            tmp_path,
            tmp_path,
            (changed, *groups[1:]),
        )
