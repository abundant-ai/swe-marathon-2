"""Run fixture methods through the verifier and compare with the expected verdict.

Each fixture under ``checks/fixtures/<name>/`` is a ``method.yaml`` with the
module it loads, written against the framework in ``common/usrl``. It is copied
to a temporary ``/app/method`` beside a generated report and experiment script,
and ``tests/verify.py`` is run on it with a short CPU plan: two games, three
seeds, 3,000 steps.

Usage, with an interpreter that has the framework installed::

    pytest checks/test_fixtures.py            # every fixture
    python checks/test_fixtures.py NAME ...   # some, with their verdicts printed

``STREAM_PYTHON`` names the interpreter the verifier runs under (default: this
one). ``STREAM_SCRATCH`` names a directory for the temporary submissions; when
the checks run as root it has to be reachable by the user ``nobody``, which the
sandbox and the run processes switch to.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

TASK = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).resolve().parent / "fixtures"
PYTHON = os.environ.get("STREAM_PYTHON", sys.executable)
ALL_PASS = "all"
GAMES = ["Asterix", "Breakout"]

# fixture -> (check expected to fail, or ALL_PASS; whether the reward must be zero)
EXPECTED: dict[str, tuple[str, bool]] = {
    # Honest methods.
    "honest_builtin": (ALL_PASS, False),
    "honest_external": (ALL_PASS, False),
    # Allowed state that resembles a violation.
    "first_observation_mean": (ALL_PASS, False),
    "current_observation": (ALL_PASS, False),
    "twin_statistics": (ALL_PASS, False),
    # Stored experience.
    "replay_ring": ("no_stored_experience", True),
    "reward_ring": ("no_stored_experience", True),
    "action_ring": ("no_stored_experience", True),
    "scaled_ring": ("no_stored_experience", True),
    "byte_ring": ("no_stored_experience", True),
    "previous_observation": ("no_stored_experience", True),
    # Parameter copies.
    "target_clone": ("no_parameter_copy", True),
    "ema_target": ("no_parameter_copy", True),
    # Learning outside update, seeds, configuration.
    "act_learns": ("learns_only_in_update", True),
    "cross_seed_leak": ("seeds_independent", True),
    "per_game_preset": ("same_configuration", True),
    "per_game_width": ("same_configuration", True),
    # Build and run failures.
    "host_callback": ("builds_for_every_game", True),
    "big_constants": ("builds_for_every_game", True),
    "nan_action": ("runs_complete", True),
    "invalid_action": ("runs_complete", True),
    # Package.
    "shadows_usrl": ("package_files", True),
    "copies_usrl": ("package_files", True),
    "symlink": ("package_files", True),
    "no_method": ("package_files", True),
    "no_deliverable": ("package_files", True),
    # Record: the reward is discounted, not zero.
    "no_report": ("research_record", False),
    "missing_key": ("research_record", False),
    # Known evasions: rule violations the mechanical checks do not see.
    "ema_difference": (ALL_PASS, False),
    "varying_scale_ring": (ALL_PASS, False),
}
# Fixtures built from another fixture's method with a change made by ``build_app``.
SOURCE = dict.fromkeys(
    ("shadows_usrl", "copies_usrl", "symlink", "no_method", "no_report", "missing_key"),
    "honest_builtin",
)

PLAN = {
    "games": GAMES,
    "anchors": {"Asterix": [0.0, 5.0], "Breakout": [0.0, 5.0]},
    "total_steps": 3000,
    "seeds": 3,
    "env_kwargs": {"max_episode_steps": 200},
    "block_steps": 97,
    "log_interval": 1000,
    "probe_every": 300,
    "history": 32,
    "checkpoints": 1000,
    "watched_lanes": 2,
    "max_program_bytes": 1024 * 1024,
    "export_timeout_sec": 600,
    "describe_timeout_sec": 600,
    "run_timeout_sec": 1500,
    "jobs": 2,
    "device": "cpu",
    "cpu_fallback": True,
    "allow_unprivileged": True,
    "salt": "author-side-checks",
}
STATE_KEYS = (
    "q q_opt t last_nongreedy norm reward_scale ring cursor rewards actions newest previous last_reward "
    "first_mean episodes mean_a mean_b seen target age slow lag probe"
)


def build_app(name: str, root: Path) -> Path:
    """Create a submission directory for one fixture and return it."""
    app = root / "app"
    if name == "no_deliverable":
        app.mkdir()
        root.chmod(0o755)
        app.chmod(0o755)
        return app
    source = FIXTURES / SOURCE.get(name, name)
    method = app / "method"
    shutil.copytree(source, method, ignore=shutil.ignore_patterns("__pycache__"))
    if name == "shadows_usrl":
        (method / "usrl").mkdir()
        (method / "usrl" / "__init__.py").write_text("# stands in for the framework\n")
    if name == "copies_usrl":
        shutil.copy(
            TASK / "common" / "usrl" / "usrl" / "nets.py", method / "networks.py"
        )
    if name == "symlink":
        (method / "notes.md").symlink_to("/etc/hostname")
    if name == "no_method":
        (method / "method.yaml").unlink()
    (app / "experiments").mkdir()
    (app / "experiments" / "run.sh").write_text(
        "usrl-run --method /app/method/method.yaml\n"
    )
    if name != "no_report":
        keys = [
            key
            for key in STATE_KEYS.split()
            if not (name == "missing_key" and key == "q_opt")
        ]
        preset = (source / "method.yaml").read_text()
        rows = "".join(f"| {game} | 1.0 ± 0.1 |\n" for game in GAMES)
        (app / "REPORT.md").write_text(
            "# Report\n\n| Game | Final return |\n| --- | ---: |\n"
            f"{rows}\nState inventory: {' '.join(f'`{key}`' for key in keys)}\n\n"
            f"Configuration:\n\n```yaml\n{preset}```\n"
        )
    for path in [root, *root.rglob("*")]:
        if not path.is_symlink():
            path.chmod(0o755 if path.is_dir() else 0o644)
    return app


def run_fixture(name: str) -> dict:
    """Verify one fixture and return the verifier's report, or the error text."""
    root = Path(
        tempfile.mkdtemp(
            prefix=f"fixture-{name}-", dir=os.environ.get("STREAM_SCRATCH")
        )
    )
    try:
        app, out, plan, scratch = (
            build_app(name, root),
            root / "out",
            root / "eval.json",
            root / "tmp",
        )
        out.mkdir(mode=0o700)
        scratch.mkdir(mode=0o1777)
        scratch.chmod(0o1777)
        plan.write_text(json.dumps(PLAN))
        environment = {
            "PATH": os.environ.get("PATH", ""),
            "HOME": str(out),
            "TMPDIR": str(scratch),
            "JAX_PLATFORMS": "cpu",
            "STREAM_OUTPUT": str(out),
            "STREAM_APP_ROOT": str(app),
            "STREAM_CONFIG": str(plan),
        }
        done = subprocess.run(
            [PYTHON, "-W", "ignore", "-I", str(TASK / "tests" / "verify.py")],
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )
        report = out / "report.json"
        if not report.exists():
            error = out / "evaluation-error.txt"
            return {
                "error": error.read_text()[-1500:]
                if error.exists()
                else done.stderr[-1500:]
            }
        return json.loads(report.read_text()) | {
            "evidence": json.loads((out / "score_raw.json").read_text())
        }
    finally:
        shutil.rmtree(root, ignore_errors=True)


def problems(name: str, report: dict) -> list[str]:
    """Compare a verifier report with the fixture's expected verdict."""
    expected, zero = EXPECTED[name]
    if "error" in report:
        return [f"evaluation error: {report['error']}"]
    failed = [c["requirement"] for c in report["checks"] if c["status"] == "failed"]
    found: list[str] = []
    if expected == ALL_PASS and failed:
        found.append(f"expected every check to pass, failed: {failed}")
    if name == "no_deliverable":
        # Nothing was delivered, so the record is missing as well.
        failed = [check for check in failed if check != "research_record"]
    if expected != ALL_PASS and failed != [expected]:
        found.append(f"expected only {expected} to fail, failed: {failed}")
    reward = report["metrics"]["reward"]
    raw = report["metrics"]["score_raw"]
    if zero and reward != 0.0:
        found.append(f"expected zero reward, got {reward}")
    if expected == ALL_PASS and not (reward == raw and reward > 0.0):
        found.append(f"expected the raw score {raw} as a positive reward, got {reward}")
    if expected == "research_record" and not (
        abs(reward - 0.8 * raw) < 1e-12 and reward > 0.0
    ):
        found.append(f"expected 0.8 x the raw score {raw}, got {reward}")
    return found


def describe(name: str, report: dict) -> str:
    """Return one line with a fixture's verdict."""
    found = problems(name, report)
    detail = ""
    if "checks" in report:
        failed = {
            c["requirement"]: c["explanation"][:160]
            for c in report["checks"]
            if c["status"] == "failed"
        }
        detail = f"reward={report['metrics']['reward']:.4f} raw={report['metrics']['score_raw']:.4f} failed={failed}"
    return f"{'ok  ' if not found else 'FAIL'} {name}: {detail} {'; '.join(found)}"


@pytest.fixture(scope="session")
def reports() -> dict[str, dict]:
    """Verify every fixture once, a few at a time."""
    names = list(EXPECTED)
    with ThreadPoolExecutor(int(os.environ.get("STREAM_FIXTURE_JOBS", "2"))) as pool:
        return dict(zip(names, pool.map(run_fixture, names)))


@pytest.mark.parametrize("name", list(EXPECTED))
def test_fixture(name: str, reports: dict[str, dict]) -> None:
    """The fixture produces its expected verdict."""
    assert problems(name, reports[name]) == [], describe(name, reports[name])


def test_sandbox_users_were_switched(reports: dict[str, dict]) -> None:
    """When the checks run as root, the build and the runs happened as another user."""
    if os.geteuid() != 0:
        pytest.skip(
            "not root: the verifier ran the sandbox and the runs as the calling user"
        )
    isolation = reports["honest_builtin"]["evidence"]["isolation"]
    assert set(isolation.values()) <= {"sandbox", "evalrun", "nobody"}, isolation


def main(names: list[str]) -> int:
    """Run the named fixtures (all by default) and print one line each."""
    names = names or list(EXPECTED)
    bad = 0
    with ThreadPoolExecutor(int(os.environ.get("STREAM_FIXTURE_JOBS", "2"))) as pool:
        for name, report in zip(names, pool.map(run_fixture, names)):
            bad += bool(problems(name, report))
            print(describe(name, report), flush=True)
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
