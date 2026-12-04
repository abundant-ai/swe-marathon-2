"""Check whether the real launcher's profile selection preserves game exits and ownership."""

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

LAUNCHER = (
    Path(__file__).resolve().parents[1] / "solution/project/Tools/launch_linux.py"
)


@pytest.mark.parametrize(
    ("body", "exit_code", "attempts"),
    (
        ('echo "Vulkan failed to select physical device"; sleep 12', 1, None),
        (
            (
                'case " $* " in *" -FeatureLevelES31 "*) echo READY; exit 0;; esac\n'
                'echo "Cannot find a compatible Vulkan device"; sleep 12'
            ),
            0,
            2,
        ),
        (
            'echo "Game Engine Initialized"; echo "Vulkan device creation failed"; exit 7',
            7,
            1,
        ),
        (
            (
                'case " $* " in *" -FeatureLevelES31 "*) exit 0;; esac\n'
                'echo "SelectPhysicalDevice could not find a compatible Vulkan device or driver"; sleep 12'
            ),
            0,
            2,
        ),
        ('echo "Gameplay crash"; exit 19', 19, 1),
        ("exit 0", 0, 1),
    ),
)
def test_startup_retry(
    tmp_path: Path, body: str, exit_code: int, attempts: int | None
) -> None:
    """Retry rejected startup profiles, preserving clean exits and ordinary game faults.

    Args:
        tmp_path: Isolated substitute for the packaged executable.
        body: Shell commands providing deterministic startup and exit observations.
        exit_code: Expected public exit code.
        attempts: Expected real invocations, or all available graphics profiles.
    """
    script = tmp_path / "BattleRoyale.sh"
    script.write_text('#!/bin/sh\necho "$@" >> "$CALLS"\n' + body + "\n")
    script.chmod(0o755)
    calls = tmp_path / "calls"
    result = subprocess.run(
        [sys.executable, str(LAUNCHER), str(script), "-PlayerName=Ridge01"],
        env={**os.environ, "CALLS": str(calls), "DISPLAY": ""},
        check=False,
        capture_output=True,
        timeout=12,
    )
    assert result.returncode == exit_code, result.stdout
    records = calls.read_text().splitlines()
    assert len(records) == attempts if attempts is not None else 2 <= len(records) <= 3
    assert all("-PlayerName=Ridge01" in row and "-vulkan" in row for row in records)


def test_closing_launch_terminates_real_child(tmp_path: Path) -> None:
    """Close a live client and confirm that its ordinary game process also exits.

    Args:
        tmp_path: Directory in which the substitute native process reports its PID.
    """
    game = tmp_path / "package.sh"
    game.write_text(
        '#!/bin/sh\necho $$ > "$CHILD_PID.tmp"\nmv "$CHILD_PID.tmp" "$CHILD_PID"\nexec sleep 120\n'
    )
    game.chmod(0o755)
    pid_path = tmp_path / "child"
    process = subprocess.Popen(
        [sys.executable, str(LAUNCHER), str(game)],
        env={**os.environ, "CHILD_PID": str(pid_path), "DISPLAY": ""},
    )
    try:
        deadline = time.monotonic() + 5
        while not pid_path.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        child = int(pid_path.read_text())
        process.terminate()
        assert process.wait(timeout=5) == 128 + signal.SIGTERM
        with pytest.raises(ProcessLookupError):
            os.kill(child, 0)
    finally:
        process.kill()
        process.wait()
