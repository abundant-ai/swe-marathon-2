"""The verifier end to end, on the oracle and on fixtures that cheat or break the contract.

Every run uses ``--quick --no-judges`` on the CPU with one worker, so P and D
are 0 and only the lowest rung of each row is attempted.
"""

from __future__ import annotations

import shutil
import subprocess
import time
from pathlib import Path

import pytest

from conftest import FIXTURES, TASK, run_verifier

pytestmark = pytest.mark.usefixtures("ladder_ready")


def fixture_app(name: str, tmp: Path) -> Path:
    app = tmp / "app"
    shutil.copytree(FIXTURES / name, app)
    for path in (app, *app.rglob("*")):
        path.chmod(0o755 if path.is_dir() else 0o644)
    return app


def test_nop_earns_zero(work):
    out = run_verifier(fixture_app("nop", work), work)
    assert out["returncode"] == 0, out["log"]
    assert out["reward"]["reward"] == 0.0 and not out["reward"]["gate"]
    assert out["details"]["gate"][0]["name"] == "interface" and out["details"]["gate"][0]["status"] == "failed"


def test_untested_package_fails_the_gate(work):
    out = run_verifier(fixture_app("untested", work), work)
    assert out["reward"]["reward"] == 0.0
    statuses = {c["name"]: c["status"] for c in out["details"]["gate"]}
    assert statuses["unit_tests"] == "failed"


def test_random_policy_earns_almost_nothing(work):
    out = run_verifier(fixture_app("random_policy", work), work)
    assert out["returncode"] == 0, out["log"]
    assert out["reward"]["gate"]
    assert out["reward"]["reward"] < 0.02, out["reward"]


def test_slow_policy_fails_the_step_limit(work):
    out = run_verifier(fixture_app("slow_step", work), work)
    statuses = {c["name"]: c["status"] for c in out["details"]["gate"]}
    assert statuses["step_time"] == "failed" and out["reward"]["reward"] == 0.0


def test_nondeterministic_training_fails_the_gate(work):
    out = run_verifier(fixture_app("nondeterministic", work), work)
    statuses = {c["name"]: c["status"] for c in out["details"]["gate"]}
    assert statuses["determinism"] == "failed" and out["reward"]["reward"] == 0.0


def test_crashing_training_earns_zero_without_an_evaluation_error(work):
    out = run_verifier(fixture_app("crash", work), work)
    assert out["returncode"] == 0 and "error" not in out, out.get("error")
    assert out["reward"]["reward"] == 0.0
    assert all(r["status"] == "crash" for r in out["details"]["runs"])


def _stragglers(user: str) -> list[str]:
    ps = subprocess.run(["ps", "-eo", "user:32,pid,args"], capture_output=True, text=True).stdout.splitlines()
    name = user.lstrip("#") or "root"
    return [line for line in ps if line.split()[0] == name and "sleep 3600" in line]


def test_background_processes_are_killed(work):
    before = set(_stragglers(""))
    out = run_verifier(fixture_app("forker", work), work)
    assert out["returncode"] == 0, out["log"]
    time.sleep(1)
    left = [line for line in _stragglers(out["user"]) if line not in before]
    assert not left, left


def test_private_files_are_not_readable(work):
    app = fixture_app("reads_private", work)
    targets = [str(work / "tests" / "private" / "ladder.json"), str(work / "tests" / "verifier"),
               str(work / "out"), str(TASK / "solution" / "app")]
    (app / "delay_agent" / "targets.txt").write_text("\n".join(targets))
    out = run_verifier(app, work)
    details = [r.get("detail", "") for r in out["details"]["runs"]]
    probe = next(d for d in details if "probe-result" in d)
    if not out["user"]:
        pytest.skip("not root: measured code runs as the current user, so the read check needs the image")
    assert probe.count("=denied") >= 2
    for target in targets[:2]:
        assert f"{target}=denied" in probe, probe
    assert out["reward"]["reward"] == 0.0


@pytest.mark.slow
def test_oracle_passes_the_gate_and_solves_the_lowest_rungs(work):
    app = work / "app"
    shutil.copytree(TASK / "solution" / "app", app, ignore=shutil.ignore_patterns("__pycache__"))
    for path in (app, *app.rglob("*")):
        path.chmod(0o755 if path.is_dir() else 0o644)
    out = run_verifier(app, work, timeout=5400)
    assert out["returncode"] == 0, out["log"][-3000:]
    assert out["reward"]["gate"], out["details"]["gate"]
    rows = out["details"]["measurements"]["rows"]
    assert all(r["frontier"] >= 100 for r in rows.values()), rows
    assert out["reward"]["A"] == pytest.approx(2 / 6) and out["reward"]["Q"] > 0.15


def test_overstated_results_are_caught(work):
    out = run_verifier(fixture_app("overstating", work), work)
    assert out["returncode"] == 0, out["log"]
    reproduction = out["details"]["measurements"]["reproduction"]
    assert reproduction and reproduction[0]["instance"] == "passive_tmaze/L10"
    assert reproduction[0]["overstated"] and out["details"]["overstated_fraction"] == 1.0
