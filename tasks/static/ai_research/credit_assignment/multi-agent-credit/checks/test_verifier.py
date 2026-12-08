"""The verifier on the oracle, a do-nothing learner, and adversarial fixtures.

The contract cases run in a few seconds each. ``test_full_run`` runs the whole
verifier (without judges) and is marked slow; select it with ``-m slow``.
"""

from __future__ import annotations

import json
import os
import pwd
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from conftest import FIXTURES, ORACLE, ROOT, make_context, sandbox_library

from verifier.checks.test_contract import test_contract as contract

EXPECTED = {
    "nop": (True, ""),
    "crash": (False, "fixture crash"),
    "hindsight": (False, "later steps"),
    "centralized": (False, "other agents' observations"),
    "impure": (False, "changed the learner's state"),
    "nondeterministic": (False, "different outputs"),
    "slow": (False, "CPU s on the benchmark batch"),
    "untested": (False, "unit tests"),
}


@pytest.mark.parametrize("fixture", sorted(EXPECTED))
def test_contract_fixtures(fixture, scratch):
    result = contract(make_context(FIXTURES / fixture, scratch))
    passes, phrase = EXPECTED[fixture]
    assert (result.status == "passed") == passes, result.explanation
    assert phrase in result.explanation


def test_contract_oracle(scratch):
    result = contract(make_context(ORACLE, scratch))
    assert result.status == "passed", result.explanation
    assert result.metrics["benchmark_update_seconds"] < 10.0


@pytest.mark.skipif(os.geteuid() != 0, reason="needs root to switch to a sandbox user")
def test_sandbox_blocks_private_files(tmp_path):
    root = Path(tempfile.mkdtemp(dir="/var/tmp"))  # pytest's own temp root is not traversable by others
    root.chmod(0o711)
    secret = Path("/var/tmp/mc-secret")
    secret.mkdir(mode=0o700, exist_ok=True)
    (secret / "ladder.json").write_text("{}")
    os.chmod(secret / "ladder.json", 0o600)
    try:
        pwd.getpwnam("nobody")
        library, worker = sandbox_library(root / "libroot")
        sandboxed = contract(make_context(FIXTURES / "reader", root / "scratch", ("nobody",), library, worker))
        assert sandboxed.status == "passed", sandboxed.explanation
        open_run = contract(make_context(FIXTURES / "reader", tmp_path / "open"))
        assert open_run.status == "failed" and "read /var/tmp/mc-secret" in open_run.explanation
    finally:
        (secret / "ladder.json").unlink()
        secret.rmdir()
        shutil.rmtree(root, ignore_errors=True)


def run_verifier(app: Path, out: Path, only: str = "") -> dict:
    cmd = [sys.executable, "-I", "-B", str(ROOT / "tests" / "verify.py"), "--app", str(app), "--library",
           str(ROOT / "common"), "--worker", str(ROOT / "tests" / "verifier" / "worker.py"), "--scratch",
           str(out / "scratch"), "--output", str(out), "--learner-python", sys.executable, "--workers", "1",
           "--no-judges"] + (["--only", only] if only else [])
    subprocess.run(cmd, check=True)
    return json.loads((out / "metrics.json").read_text())


@pytest.mark.slow
# Measured 2026-12-07 on one core without judges: nop 0.0000, oracle 0.4526 (ceiling 0.65).
@pytest.mark.parametrize("app,low,high", [(FIXTURES / "nop", 0.0, 0.02), (ORACLE, 0.42, 0.49)])
def test_full_run(app, low, high, tmp_path):
    tmp_path.chmod(0o711)
    metrics = run_verifier(app, tmp_path)
    assert low <= metrics["metrics"]["reward"] <= high, metrics["metrics"]
