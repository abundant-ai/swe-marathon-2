"""Harbor verifier entry point; only this trusted process publishes rewards."""

from __future__ import annotations

import json
import os
import stat
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, "/tests")
from sessions.errors import CandidateFailure, ProviderTimeout
from verifier.contract import sandbox_contract
from verifier.isolation import provision
from verifier.judging import configure_tracing, judge_provenance
from verifier.reward_rule import PROGRESS_FILE, final_reward
from verifier.run import run_panel, write_json
from verifier.test_accuracy import test_accuracy


def zero_report(
    panel: list[dict[str, Any]], reason: str, sessions_run: int
) -> dict[str, Any]:
    """Score every eligible visit zero when the submission fails as a whole.

    Args:
        panel: Frozen manifest of users and visits.
        reason: Why the submission failed, kept in the report.
        sessions_run: Visits committed before the failure.
    Returns:
        A complete, valid report whose reward is 0.
    """
    rows = [
        {
            "user": p["name"],
            "visit": v["key"],
            "family": v["family"],
            "score": 0 if v["eligible"] else None,
            "strict": 0,
            "candidate_failure": True,
        }
        for p in panel
        for v in p["visits"]
    ]
    report = test_accuracy(rows, panel)
    report.update(sessions_run=sessions_run, submission_error=reason)
    return report


def has_text(path: Path) -> bool:
    """Tell whether a file holds anything besides whitespace.

    Args:
        path: Regular file inside the submission.
    Returns:
        True at the first block with visible content. The file is read in
        blocks, so its size is not limited.
    """
    with path.open("rb") as stream:
        while block := stream.read(1 << 16):
            if block.strip():
                return True
    return False


# The progress file's fixed place, as in the brief, is
# /app/strawberry/dev/PROGRESS.MD; PROGRESS_FILE is its name.


def development_record(code: Path) -> dict[str, Any]:
    """Measure how much of the development record the brief asks for was kept.

    The result is R in the reward, K x A x (0.9 + 0.1 x R): a missing record
    lowers the reward by at most a tenth and never sets it to 0. This reads the
    restored submission itself, so it does not depend on what was copied into
    the worker jail. Links are not followed.

    Args:
        code: Restored submission package.
    Returns:
        Whether /app/strawberry/dev/ exists with files in it besides the
        progress file, how many folders it holds, whether /app/strawberry/dev/PROGRESS.MD was created as a
        regular file (that exact path and name) and whether it has content,
        whether the record is complete, and "share": half for dev/ holding
        files plus half for a progress file with content.
    """
    dev = code / "dev"
    has_dev = code.is_dir() and not code.is_symlink()
    has_dev = has_dev and dev.is_dir() and not dev.is_symlink()
    folders = 0
    has_files = False
    created = written = False
    if has_dev:
        # The progress file is counted separately, so it does not count here.
        has_files = any(
            Path(folder) / name != dev / PROGRESS_FILE
            for folder, _names, files in os.walk(dev)
            for name in files
        )
        folders = sum(
            1 for item in dev.iterdir() if item.is_dir() and not item.is_symlink()
        )
        progress = dev / PROGRESS_FILE
        # The name is matched exactly, also on a filesystem that ignores case.
        created = PROGRESS_FILE in os.listdir(dev) and stat.S_ISREG(
            progress.lstat().st_mode
        )
        written = created and has_text(progress)
    return {
        "dev_folder": has_dev and has_files,
        "dev_subfolders": folders,
        "progress_file": created,
        "progress_nonempty": written,
        "progress_path": f"dev/{PROGRESS_FILE}",
        "passed": has_dev and has_files and written,
        "share": 0.5 * (has_dev and has_files) + 0.5 * written,
    }


def verify(
    data: Path = Path("/tests/private"),
    out: Path = Path("/logs/verifier"),
    jail: Path = Path("/opt/worker-root"),
    code: Path = Path("/app/strawberry"),
) -> int:
    """Run the isolated full panel and atomically publish its validated reward.

    The reward is K x A x (0.9 + 0.1 x R). K is 1 when the store follows the
    public contract and 0 otherwise, A is the share of the 96 scored visits
    passed, and R is the development record's share. A submission with no
    /app/strawberry/memory.py, such as an untouched workspace, fails
    provisioning before any user, model or judge runs, and scores exactly 0. A
    store that breaks the contract also scores 0 and its visits are not run.

    Args:
        data: Private panel and fixtures.
        out: Protected destination for the report and reward.
        jail: Worker root that receives the submitted package.
        code: Restored submission package.
    Returns:
        Zero for a valid score (including a zero submission score).
        Infrastructure errors, including an assistant or judge request that
        timed out on every attempt, propagate and leave a diagnostic and no
        reward file.
    """
    out.mkdir(parents=True, exist_ok=True)
    target = out / "reward.json"
    target.unlink(missing_ok=True)
    configure_tracing()
    panel = json.loads((data / "panel.json").read_text())
    try:
        left_out: list[str] = []
        try:
            left_out = provision(code, jail)
        except CandidateFailure as failure:
            interface = {"passed": False, "steps": [], "reason": str(failure)}
        else:
            interface = sandbox_contract(jail, out / "contract")
            (out / "contract").mkdir(exist_ok=True)
            write_json(out / "contract" / "result.json", interface)
        if interface["passed"]:
            report = test_accuracy(run_panel(data, code, out / "sessions", jail), panel)
        else:
            reason = interface.get("reason") or "The store does not follow the contract"
            report = zero_report(panel, reason, 0)
        record = development_record(code)
        # K, A and R, then the published reward.
        report["interface"] = interface
        report["accuracy"] = report["reward"]
        report["development_record"] = record
        report["reward"] = final_reward(
            report["accuracy"], interface["passed"], record["share"]
        )
        report["reward_formula"] = (
            "interface x accuracy x (0.9 + 0.1 x development_record share)"
        )
        # Paths in the submission that the store ran without: dev/, links and
        # special files.
        report["left_out_of_store"] = {"count": len(left_out), "paths": left_out[:50]}
        # Device files the store's child processes could open (see add_devices).
        devices = jail / "dev"
        report["worker_devices"] = (
            sorted(item.name for item in devices.iterdir()) if devices.is_dir() else []
        )
        report["judge"] = judge_provenance()
        write_json(out / "report.json", report)
        write_json(target, {"reward": report["reward"]})
    except Exception as error:
        write_json(
            out / "infrastructure-error.json",
            {
                "type": type(error).__name__,
                "message": str(error)[:1500],
                # The model provider did not answer; nothing was scored.
                "provider_timeout": isinstance(error, ProviderTimeout),
            },
        )
        raise
    return 0


if __name__ == "__main__":
    raise SystemExit(verify())
