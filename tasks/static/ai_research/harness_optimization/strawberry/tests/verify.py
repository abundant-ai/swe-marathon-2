"""Harbor verifier entry point; only this trusted process publishes rewards."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, "/tests")
from sessions.errors import CandidateFailure, ProviderTimeout
from verifier.contract import sandbox_contract
from verifier.isolation import provision
from verifier.judging import configure_tracing, judge_provenance
from verifier.reward_rule import final_reward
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


def verify(
    data: Path = Path("/tests/private"),
    out: Path = Path("/logs/verifier"),
    jail: Path = Path("/opt/worker-root"),
    code: Path = Path("/app/strawberry"),
) -> int:
    """Run the isolated full panel and atomically publish its validated reward.

    The reward is K x A. K is 1 when the store follows the public contract and
    0 otherwise, and A is the share of the 96 scored visits passed. A
    submission with no /app/strawberry/memory.py, such as an untouched
    workspace, fails provisioning before any user, model or judge runs, and
    scores exactly 0. A store that breaks the contract also scores 0 and its
    visits are not run.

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
        # K and A, then the published reward.
        report["interface"] = interface
        report["accuracy"] = report["reward"]
        report["reward"] = final_reward(report["accuracy"], interface["passed"])
        report["reward_formula"] = "interface x accuracy"
        # Paths in the submission that the store ran without: links and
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
