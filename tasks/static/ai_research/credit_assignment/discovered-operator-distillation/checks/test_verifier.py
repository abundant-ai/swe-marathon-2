"""End-to-end runs of the verifier on fixture submissions, and adversarial unit checks.

The end-to-end runs use ``--quick --no-judges`` with one worker and no sandbox users. Runs marked
``slow`` take several minutes each: ``pytest -m slow checks/test_verifier.py``.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
from rulelab.references import symbolic_reference

from verifier.safety import check_instance, parse_claim, suite

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "checks" / "fixtures"


def verify(app: Path, tmp: Path) -> tuple[int, dict]:
    """Run the verifier on ``app``; return the exit status and metrics (empty when no reward was written)."""
    out = tmp / "out"
    cmd = [sys.executable, "-I", "-B", str(ROOT / "tests" / "verify.py"), "--app", str(app),
           "--library", str(ROOT / "common"), "--worker", str(ROOT / "tests" / "verifier" / "worker.py"),
           "--rule-python", sys.executable, "--private", str(ROOT / "tests" / "private"),
           "--scratch", str(tmp / "scratch"), "--output", str(out), "--sandbox-user", "", "--quick",
           "--no-judges", "--workers", "1"]
    status = subprocess.run(cmd, check=False, capture_output=True, text=True, timeout=3600).returncode
    metrics = json.loads((out / "metrics.json").read_text()) if (out / "reward.json").exists() else {}
    return status, metrics


def statuses(metrics: dict) -> dict[str, str]:
    return {c["requirement"]: c["status"] for c in metrics["checks"]}


def install(name: str, tmp: Path) -> Path:
    app = tmp / "app"
    shutil.copytree(FIXTURES / name, app)
    return app


@pytest.mark.parametrize("fixture", ["nop", "peeking", "slow"])
def test_contract_failures_score_zero(fixture, tmp_path):
    status, metrics = verify(install(fixture, tmp_path), tmp_path)
    assert status == 0
    assert metrics["metrics"]["reward"] == 0.0
    assert statuses(metrics)["contract"] == "failed"


def test_false_safety_claim_is_refuted():
    """Q(1) claimed safe everywhere off-policy: the exact tier finds in-claim failures."""
    claim = parse_claim(json.loads((FIXTURES / "unsafe_claim/rule_discovery/safety/claim.json").read_text()))
    rule = symbolic_reference("q_lambda", lam=1.0)
    rng = np.random.default_rng(0)
    found = [i for i in suite(5, {"evaluation": {"long": 12, "wide": 6}}) if i.mode == "evaluation"]
    checks = [check_instance(rule.targets, i, claim, rng, 8, 1e-8, 0.999999, 1e-9) for i in found]
    assert any(c.in_claim and not c.passed for c in checks)


def test_retrace_claim_holds():
    claim = parse_claim(json.loads((FIXTURES / "retrace/rule_discovery/safety/claim.json").read_text()))
    rule = symbolic_reference("retrace", lam=0.9)
    rng = np.random.default_rng(0)
    found = [i for i in suite(5, {"evaluation": {"long": 6, "wide": 6, "mixed": 6}})]
    checks = [check_instance(rule.targets, i, claim, rng, 8, 1e-8, 0.999999, 1e-9) for i in found]
    assert all(c.passed for c in checks if c.in_claim)


@pytest.mark.slow
def test_reference_fixture_scores_partially(tmp_path):
    status, metrics = verify(install("retrace", tmp_path), tmp_path)
    assert status == 0
    reward = metrics["metrics"]["reward"]
    assert 0.1 < reward < 0.7, reward


@pytest.mark.slow
def test_oracle_passes_every_mechanical_check(tmp_path):
    """Quick run without judges: 0.347 on 2026-12-07 (Retrace fixture 0.330); the judges add P and R."""
    app = tmp_path / "app"
    shutil.copytree(ROOT / "solution" / "app", app)
    status, metrics = verify(app, tmp_path)
    assert status == 0
    assert statuses(metrics)["contract"] == "passed"
    found = {c["requirement"]: c["metrics"] for c in metrics["checks"]}
    assert found["counterexamples"]["invalid"] == 0 and found["counterexamples"]["valid"] == 25
    assert found["safety"]["violation"] == 0 and found["safety"]["score"] >= 0.7
    assert found["fidelity"]["score"] > 0.9
    assert metrics["metrics"]["reward"] > 0.3, metrics["metrics"]
