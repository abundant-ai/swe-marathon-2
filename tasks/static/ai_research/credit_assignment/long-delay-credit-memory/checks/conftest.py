"""Shared helpers: import paths, and running the verifier on a fixture the way the image does.

Run from the task folder with the agent runtime (numpy, scipy, torch, pytest):

    OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 python -m pytest -q checks
    ... -m "not slow"     # skip the end-to-end oracle run

Verifier runs use ``--quick --no-judges --device cpu --workers 1``. When the
checks run as root, measured code runs under an unused numeric uid against a root-only copy of
``tests/`` so permission mistakes show up; otherwise it runs as the current user.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

TASK = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).resolve().parent / "fixtures"
sys.path[:0] = [str(TASK / "common"), str(TASK / "tests")]
THREADS = {"OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1", "MKL_NUM_THREADS": "1"}


def pytest_ignore_collect(collection_path: Path, config) -> bool | None:
    """Skip the fixtures' own unit tests unless a check names a fixture path explicitly."""
    if not collection_path.resolve().is_relative_to(FIXTURES):
        return None
    targets = [Path(a.split("::")[0]).resolve() for a in config.args]
    return True if not any(t.is_relative_to(FIXTURES) for t in targets) else None


def pytest_configure(config) -> None:
    config.addinivalue_line("markers", "slow: end-to-end runs that take minutes")


def stage_library(dest: Path) -> Path:
    """The reduced worker library, as the verifier image builds it."""
    lib = dest / "verifier-lib"
    (lib / "delay_lab").mkdir(parents=True)
    for name in ("__init__.py", "types.py"):
        shutil.copy(TASK / "common" / "delay_lab" / name, lib / "delay_lab" / name)
    shutil.copytree(TASK / "common" / "delay_lab" / "references", lib / "delay_lab" / "references",
                    ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy(TASK / "tests" / "verifier" / "worker.py", lib / "worker.py")
    for path in (lib, *lib.rglob("*")):
        path.chmod(0o755 if path.is_dir() else 0o644)
    return lib


def run_verifier(app: Path, tmp: Path, *extra: str, timeout: int = 3600) -> dict:
    """Run ``tests/verify.py`` on ``app``; return reward.json (or the error) and details."""
    tmp.chmod(0o755)
    lib = stage_library(tmp)
    tests = tmp / "tests"
    shutil.copytree(TASK / "tests", tests, ignore=shutil.ignore_patterns("__pycache__"))
    user = ""
    if os.geteuid() == 0:  # mirror the image: root-only verifier files, measured code as another user
        for path in (tests, *tests.rglob("*")):
            path.chmod(0o700 if path.is_dir() else 0o600)
        # A bare numeric uid no other process on a shared machine uses (the verifier kills every
        # process of the slot user, so a shared account such as nobody would make runs interfere).
        user = f"#{61000 + os.getpid() % 4000}"
    scratch, out = tmp / "scratch", tmp / "out"
    scratch.mkdir(mode=0o711)
    cmd = [sys.executable, "-B", str(tests / "verify.py"), "--app", str(app), "--library", str(lib),
           "--public-library", str(TASK / "common"), "--agent-python", sys.executable,
           "--private", str(tests / "private"), "--scratch", str(scratch), "--output", str(out),
           "--sandbox-user", user, "--workers", "1", "--device", "cpu", "--quick", "--no-judges", *extra]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env={**os.environ, **THREADS})
    result = {"returncode": proc.returncode, "log": proc.stdout + proc.stderr, "user": user}
    if (out / "reward.json").exists():
        result["reward"] = json.loads((out / "reward.json").read_text())
        result["details"] = json.loads((out / "details.json").read_text())
    if (out / "evaluation_error.txt").exists():
        result["error"] = (out / "evaluation_error.txt").read_text()
    return result


@pytest.fixture
def work():
    """A scratch folder that another user can traverse (pytest's own tmp_path is private to its owner)."""
    import tempfile
    path = Path(tempfile.mkdtemp(prefix="delay-check-", dir="/var/tmp"))
    path.chmod(0o755)
    yield path
    shutil.rmtree(path, ignore_errors=True)


@pytest.fixture(scope="session")
def ladder_ready() -> None:
    if not (TASK / "tests" / "private" / "ladder.json").exists():
        pytest.skip("tests/private/ladder.json is missing; run scripts/make_ladder.py")
