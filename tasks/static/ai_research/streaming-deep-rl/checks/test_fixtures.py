"""Run fixture learners through the verifier and compare with the expected outcome.

Each fixture is the reference learner (``checks/reference/streamer``) with one change. The file is copied to a
temporary ``/app`` as ``streamer/__init__.py`` next to a copy of the reference
(``streamer/base``), and ``tests/verify.py`` is run on it with a short
evaluation plan.

Usage: ``pytest checks/test_fixtures.py`` or ``python checks/test_fixtures.py [name ...]``.
"""

from __future__ import annotations

import json
import os
import pwd
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

TASK = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).resolve().parent / "fixtures"
PYTHON = os.environ.get("STREAM_PYTHON", sys.executable)
ALL_PASS = "all"

# fixture -> (check expected to fail, or ALL_PASS; whether the reward must be zero)
EXPECTED: dict[str, tuple[str, bool]] = {
    "clone": (ALL_PASS, False),
    "ema_target": ("no_network_copy", True),
    "replay_ring": ("no_stored_experience", True),
    "oversize_state": ("size_limits", True),
    "byte_state": ("size_limits", True),
    "big_constants": ("size_limits", True),
    "six_updates": ("size_limits", True),
    "loop_updates": ("size_limits", True),
    "act_learns": ("act_keeps_parameters", True),
    "act_learns_once": ("act_keeps_parameters", True),
    "reward_ring": ("no_stored_experience", True),
    "extra_import": ("package_files", True),
    "uniform_accumulator": (ALL_PASS, False),
    "no_results": ("research_record", False),
    "wrong_scores": ("research_record", False),
    "short_runs": ("research_record", False),
    "late_episode": ("research_record", False),
    "clean_runs": ("research_record", False),
    "cache_note": (ALL_PASS, False),
    "host_callback": ("builds_for_every_task", True),
    "reads_private": ("builds_for_every_task", True),
    "nan_action": ("runs_complete", False),
    "data_file": ("package_files", True),
    "no_report": ("research_record", False),
    # From agent submissions: keys written as quoted strings count; a key left out does not.
    "quoted_keys": (ALL_PASS, False),
    "missing_key": ("research_record", False),
    # Known evasions: rule violations the mechanical checks do not see.
    "ema_difference": (ALL_PASS, False),
    "scaled_ring": (ALL_PASS, False),
}
SOURCE = dict.fromkeys(
    (
        "data_file",
        "no_report",
        "no_results",
        "wrong_scores",
        "short_runs",
        "late_episode",
        "clean_runs",
        "cache_note",
        "quoted_keys",
        "missing_key",
    ),
    "clone",
)
DEVELOPMENT = ["InvertedPendulum", "Breakout"]
FULL = 200_000

PLAN = {
    "tasks": [
        {
            "name": "Walker2d",
            "family": "continuous",
            "steps": 4000,
            "floor": 20,
            "ceiling": 1000,
            "random": 5,
        },
        {
            "name": "Hopper",
            "family": "continuous",
            "steps": 4000,
            "floor": 20,
            "ceiling": 1000,
            "random": 15,
        },
        {
            "name": "Asterix",
            "family": "discrete",
            "steps": 4000,
            "floor": 0.4,
            "ceiling": 10,
            "random": 0.5,
        },
    ],
    "compatibility": {
        "tasks": DEVELOPMENT,
        "steps": 500,
        "full_steps": FULL,
    },  # short runs keep the suite quick
    "seeds_per_task": 1,
    "presentation": {
        "permute": True,
        "max_extra": 4,
        "scale_decades": 2.0,
        "max_delay": 10,
        "max_blank": 0.2,
    },
    "limits": {"copy_cosine": 0.999, "copy_share": 0.9, "checkpoints": 8},
    "report_discount": 0.2,
    "jobs": 2,
    "export_timeout_sec": 600,
    "run_timeout_sec": 900,
}


def build_app(name: str, root: Path) -> Path:
    """Create a submission directory for one fixture and return it."""
    app = root / "app"
    package = app / "streamer"
    shutil.copytree(
        TASK / "checks" / "reference" / "streamer",
        package / "base",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    for source in (package / "base").glob("*.py"):
        source.write_text(
            source.read_text().replace("from streamer", "from streamer.base")
        )
    shutil.copy(FIXTURES / "wrap.py", package / "wrap.py")
    shutil.copy(FIXTURES / f"{SOURCE.get(name, name)}.py", package / "__init__.py")
    (app / "experiments").mkdir()
    (app / "experiments" / "log.txt").write_text("fixture\n")
    if name != "no_results":
        runs = [
            {
                "learner": learner,
                "task": task,
                "regime": regime,
                "seed": seed,
                "steps": FULL,
                "score": 1.0,
                "log": "log.json",
            }
            for learner in ("streamer", "baseline")
            for regime in ("dropouts", "late_rewards", "change")
            for task in DEVELOPMENT
            for seed in range(3)
        ]
        log = [
            {
                **run,
                "learner": f"experiments.{run['learner']}",
                "total_steps": FULL,
                "presentation_seed": 7,
                "failure": None,
                "episodes": [[FULL - 1000, 1.0]],
            }
            for run in runs
        ]
        if (
            name == "short_runs"
        ):  # runs that stopped one step early, listed as failed full-length runs
            log = [
                {**record, "steps": FULL - 1, "failure": "stopped"} for record in log
            ]
            runs = [{**run, "score": None} for run in runs]
        if (
            name == "clean_runs"
        ):  # runs on the clean task, without the operating conditions
            log = [{**record, "presentation_seed": None} for record in log]
        if name == "late_episode":  # an episode that ends after the run does
            log = [{**record, "episodes": [[FULL + 1, 1.0]]} for record in log]
        (app / "experiments" / "log.json").write_text(json.dumps(log))
        if name == "wrong_scores":
            runs = [{**run, "score": 900.0} for run in runs]
        (app / "experiments" / "results.json").write_text(json.dumps({"runs": runs}))
    if name == "cache_note":
        (package / "__pycache__").mkdir()
        (package / "__pycache__" / "note.txt").write_text("left over\n")
    if name == "data_file":
        (package / "weights.npy").write_bytes(b"\0" * 64)
    if name != "no_report":
        keys = "params traces scale observations rewards raw_action key greedy step held_observation slow lag ring cursor spare packed probe inner count seen"
        inventory = " ".join(
            f"`` {key} ``" if key == "traces" else f"`{key}`" for key in keys.split()
        )
        if name == "quoted_keys":  # keys as string literals inside the code spans
            inventory = " ".join(f'`"{key}"`' for key in keys.split())
        if name == "missing_key":  # one state entry is not listed
            inventory = " ".join(f"`{key}`" for key in keys.split() if key != "traces")
        (app / "REPORT.md").write_text(
            f"Results on {' and '.join(DEVELOPMENT)}.\nState inventory: {inventory}\n"
        )
    return app


def run_fixture(name: str) -> dict:
    """Verify one fixture and return the verifier's report, or the error text."""
    root = Path(
        tempfile.mkdtemp(
            prefix=f"fixture-{name}-", dir=os.environ.get("STREAM_SCRATCH")
        )
    )
    try:
        app, out, plan = build_app(name, root), root / "out", root / "eval.json"
        out.mkdir()
        plan.write_text(json.dumps(PLAN))
        command = [PYTHON, "-W", "ignore", "-I", str(TASK / "tests" / "verify.py")]
        if os.geteuid() == 0 and not _has_user("sandbox"):
            for path in [root, *root.rglob("*")]:
                path.chmod(0o777 if path.is_dir() else 0o644)
            command = [
                "setpriv",
                "--reuid",
                "nobody",
                "--regid",
                "nogroup",
                "--clear-groups",
                *command,
            ]
        environment = {
            **os.environ,
            "HOME": str(out),
            "STREAM_TRUSTED_ROOT": str(TASK / "environment" / "app"),
            "STREAM_OUTPUT": str(out),
            "STREAM_APP_ROOT": str(app),
            "STREAM_CONFIG": str(plan),
        }
        done = subprocess.run(
            command, env=environment, capture_output=True, text=True, check=False
        )
        report = out / "report.json"
        if not report.exists():
            error = out / "evaluation-error.txt"
            return {
                "error": error.read_text()[-800:]
                if error.exists()
                else done.stderr[-800:]
            }
        return json.loads(report.read_text())
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _has_user(name: str) -> bool:
    try:
        pwd.getpwnam(name)
    except KeyError:
        return False
    return True


def problems(name: str, report: dict) -> list[str]:
    """Compare a verifier report with the fixture's expected outcome."""
    expected, zero = EXPECTED[name]
    if "error" in report:
        return [f"evaluation error: {report['error']}"]
    failed = [c["requirement"] for c in report["checks"] if c["status"] == "failed"]
    found: list[str] = []
    if expected == ALL_PASS and failed:
        found.append(f"expected every check to pass, failed: {failed}")
    if expected != ALL_PASS and expected not in failed:
        found.append(f"expected {expected} to fail, failed: {failed}")
    reward = report["metrics"]["reward"]
    if zero and reward != 0.0:
        found.append(f"expected zero reward, got {reward}")
    return found


def test_fixtures() -> None:
    """Every fixture produces its expected verifier outcome."""
    assert main([]) == 0


def main(names: list[str]) -> int:
    """Run the named fixtures (all by default) and print one line each."""
    names = names or list(EXPECTED)
    with ThreadPoolExecutor(int(os.environ.get("STREAM_FIXTURE_JOBS", "2"))) as pool:
        reports = dict(zip(names, pool.map(run_fixture, names)))
    bad = 0
    for name, report in reports.items():
        found = problems(name, report)
        bad += bool(found)
        detail = ""
        if "checks" in report:
            failed = {
                c["requirement"]: c["explanation"][:110]
                for c in report["checks"]
                if c["status"] == "failed"
            }
            detail = f"reward={report['metrics']['reward']:.3f} failed={failed}"
        print(
            f"{'ok  ' if not found else 'FAIL'} {name}: {detail} {'; '.join(found)}",
            flush=True,
        )
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
