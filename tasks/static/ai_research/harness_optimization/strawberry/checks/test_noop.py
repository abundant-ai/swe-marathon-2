"""An untouched workspace must score exactly 0 without running any user or model."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_development_image_ships_no_memory_code() -> None:
    """Leave /app/strawberry empty so doing nothing leaves nothing to run."""
    dockerfile = (ROOT / "environment/Dockerfile").read_text()
    assert "mkdir -p /app/strawberry" in dockerfile
    assert not [
        line
        for line in dockerfile.splitlines()
        if line.startswith(("COPY", "ADD")) and "/app/strawberry" in line
    ]
    assert not list((ROOT / "environment").rglob("memory.py"))


@pytest.mark.parametrize("workspace", ["missing", "empty", "stray_file"])
def test_noop_submission_scores_exactly_zero(
    workspace: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Publish reward 0 for a missing or empty package, with no session or judge run.

    Args:
        workspace: How Harbor may restore an untouched /app/strawberry.
        tmp_path: Stand-in for the verifier's output, jail and package paths.
        monkeypatch: Fail the test if any session, model or judge call starts.
    """
    import verify
    from verifier import judging

    def forbidden(*args: object, **kwargs: object) -> None:
        """A no-op submission must not reach the assistant, the store or the judge."""
        raise AssertionError("A no-op submission started an evaluation run")

    monkeypatch.setattr(verify, "run_panel", forbidden)
    monkeypatch.setattr(judging, "assess", forbidden)
    monkeypatch.setattr(verify, "configure_tracing", lambda: None)
    code = tmp_path / "app" / "strawberry"
    if workspace != "missing":
        code.mkdir(parents=True)
    if workspace == "stray_file":
        (code / "notes.md").write_text("Nothing implemented.")
    out = tmp_path / "logs"
    for _ in range(2):  # The same inputs give the same result every time.
        assert verify.verify(ROOT / "tests/private", out, tmp_path / "jail", code) == 0
        assert json.loads((out / "reward.json").read_text()) == {"reward": 0.0}
    report = json.loads((out / "report.json").read_text())
    assert report["passed"] == 0 and report["eligible"] == 96
    assert report["sessions_run"] == 0
    assert report["submission_error"] == "Missing /app/strawberry/memory.py"
    assert not (out / "infrastructure-error.json").exists()
    assert not (tmp_path / "jail").exists()


def test_noop_launch_profile_matches_the_oracle_profile() -> None:
    """Launch the no-op baseline exactly like the oracle, with only the agent changed."""
    import yaml

    nop = yaml.safe_load((ROOT / "scripts/oddish-nop.yaml").read_text())
    oracle = yaml.safe_load((ROOT / "scripts/oddish-oracle.yaml").read_text())
    assert nop["agents"] == [{"name": "nop", "n_trials": 1}]
    assert {k: v for k, v in nop.items() if k != "agents"} == {
        k: v for k, v in oracle.items() if k != "agents"
    }


def test_provisioned_package_is_readable_under_the_verifier_umask(
    tmp_path: Path,
) -> None:
    """Keep the submission importable by the worker user when test.sh sets umask 077."""
    import os
    import stat

    from verifier.isolation import provision

    assert "umask 077" in (ROOT / "tests/test.sh").read_text()
    code = tmp_path / "submission"
    (code / "parts").mkdir(parents=True)
    (code / "memory.py").write_text("x = 1\n")
    (code / "parts" / "rank.py").write_text("y = 2\n")
    helper = code / "parts" / "helper.sh"
    helper.write_text("#!/bin/sh\necho ok\n")
    helper.chmod(0o755)
    jail = tmp_path / "jail"
    previous = os.umask(0o077)
    try:
        provision(code, jail)
    finally:
        os.umask(previous)

    def mode(path: Path) -> int:
        """Return the permission bits only."""
        return stat.S_IMODE(path.stat().st_mode)

    package = jail / "app/strawberry"
    assert mode(package) == 0o755 and mode(package / "parts") == 0o755
    assert mode(package / "memory.py") == 0o444
    assert mode(package / "parts" / "rank.py") == 0o444
    assert mode(package / "parts" / "helper.sh") == 0o555
    assert mode(jail / "state") == 0o711


def test_copy_state_preserves_execute_bits_under_verifier_umask(tmp_path: Path) -> None:
    """Keep executable files in saved state runnable while keeping regular files 0o600.

    Args:
        tmp_path: Stand-in for a committed checkpoint and restored live state.
    """
    import os
    import stat

    from verifier.isolation import copy_state

    source = tmp_path / "saved"
    source.mkdir()
    data = source / "notes.sqlite"
    data.write_text("rows")
    data.chmod(0o644)
    tool = source / "run.sh"
    tool.write_text("#!/bin/sh\nexit 0\n")
    tool.chmod(0o700)
    dest = tmp_path / "live"
    previous = os.umask(0o077)
    try:
        copy_state(source, dest)
    finally:
        os.umask(previous)

    assert stat.S_IMODE((dest / "notes.sqlite").stat().st_mode) == 0o600
    assert stat.S_IMODE((dest / "run.sh").stat().st_mode) == 0o700


def test_worker_path_prepends_venv_bin_to_match_development(tmp_path: Path) -> None:
    """Give worker subprocesses the same /opt/venv/bin PATH prefix as the dev image.

    Args:
        tmp_path: Holds the one-file store that reports its inherited PATH.
    """
    from test_time_limits import launch, request, store

    app = store(
        tmp_path,
        recall='import os\nreturn MemoryContext(text=os.environ.get("PATH", ""))',
    )
    path_value = launch(app).recall(request()).text
    assert path_value == "/opt/venv/bin:/usr/local/bin:/usr/bin:/bin"
    assert (
        "ENV PATH=/opt/venv/bin:$PATH" in (ROOT / "environment/Dockerfile").read_text()
    )
