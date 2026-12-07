"""Shared paths and a verifier context builder for the author checks.

Run from the repository root with the verifier environment:

    tasks/static/ai_research/credit_assignment/multi-agent-credit/verifier-env/.venv/bin/python -m pytest \
        tasks/static/ai_research/credit_assignment/multi-agent-credit/checks -q

Set the BLAS thread variables to 1 and pin to one core with ``taskset`` on shared machines.
"""

from __future__ import annotations

import os
import shutil
import sys
from dataclasses import replace
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "common"), str(ROOT / "tests"), str(ROOT / "solution" / "app")]
for name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(name, "1")

FIXTURES = ROOT / "checks" / "fixtures"
ORACLE = ROOT / "solution" / "app"


def sandbox_library(tmp: Path) -> tuple[Path, Path]:
    """A world-readable copy of the trusted library and worker, as in the image."""
    library = tmp / "lib"
    shutil.copytree(ROOT / "common" / "coop_lab", library / "coop_lab",
                    ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy(ROOT / "tests" / "verifier" / "worker.py", library / "worker.py")
    for path in [tmp, library, *library.rglob("*")]:
        path.chmod(0o755 if path.is_dir() else 0o644)
    return library, library / "worker.py"


def make_context(app: Path, scratch: Path, users: tuple[str, ...] = (), library: Path | None = None,
                 worker: Path | None = None, cases=(), references=None):
    """A verifier context for local checks (one worker, no judges)."""
    from verifier.config import load_config
    from verifier.contracts import VerificationContext
    limits, scoring, judge = load_config()
    scratch.mkdir(parents=True, exist_ok=True)
    scratch.chmod(0o711)
    return VerificationContext(
        app=app, library=library or ROOT / "common", worker=worker or ROOT / "tests" / "verifier" / "worker.py",
        private=ROOT / "tests" / "private", output=scratch, scratch=scratch, sandbox_users=users,
        learner_python=Path(sys.executable), limits=replace(limits, workers=1), scoring=scoring, judge=judge,
        judges_enabled=False, cases=cases, references=references or {})


@pytest.fixture
def scratch(tmp_path: Path) -> Path:
    """A scratch directory the sandbox users can traverse."""
    tmp_path.chmod(0o711)
    return tmp_path / "scratch"
