"""Harbor entry point: builds the submission, grades it against the gold run live on every case
(upstream's tutorials, examples and benchmarks, the harvested command-line, algorithm, option,
format, post-processing, broken-input, printing, GUI-session and API cases, and the hand-written
feature cases), runs the computer-use rubric (the submission's GUI beside the real Gmsh's), and
writes the report and reward to /logs/verifier. Runs as root; the submission's processes run as
uid 10001 and cannot read the gold, the cases or the gold's outputs (/opt/gold, /data, /tests and
/run/verifier are root-only). The checks and the reward are in verifier/runner.py."""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # run with python -I
from verifier.contracts import EvaluationError, VerificationContext
from verifier.harness import block_network, kill_user, processors
from verifier.runner import verify

APP = Path("/app/rebuild")
DATA = Path("/data")
GOLD = Path("/opt/gold")
OUTPUT = Path("/logs/verifier")
RUN = Path("/run/verifier")
UID = 10001
BUILD_TIMEOUT = 2 * 3600
GRADE_TIMEOUT = 4 * 3600 + 1800
CUA_TIMEOUT = (
    3 * 3600 + 900
)  # with the build: 9.75 h, inside task.toml's 10 h verifier timeout
RESERVE = OUTPUT / ".reward.reserve"


def report_of(context, result, error) -> dict:
    report = dict(context.report) if context else {}
    report["error"] = error
    if result is not None:
        report["metrics"] = dict(result.metrics)
        report["passed"] = result.passed
        report["checks"] = [
            {
                "requirement": c.requirement,
                "status": c.status,
                "explanation": c.explanation,
                "metrics": dict(c.metrics),
            }
            for c in result.checks
        ]
    return report


def main() -> int:
    """Run the verifier and publish raw scores before the final reward.

    Returns:
        Zero for a graded submission or one if evaluation fails.
    """
    OUTPUT.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(OUTPUT, 0o700)
    for name in ("raw_scores.json", "reward.json", "reward.txt", "metrics.json"):
        (OUTPUT / name).unlink(missing_ok=True)
    RESERVE.write_bytes(b" " * 4096)
    t0 = time.time()
    context = None
    try:
        if os.geteuid() != 0:
            raise EvaluationError(
                "the verifier must start as root to run the submission as another user"
            )
        for p in (
            DATA / "cases",
            DATA / "tree",
            DATA / "api/gmsh.py",
            GOLD / "bin/gmsh",
            HERE / "verifier/data/excluded.json",
        ):
            if not p.exists():
                raise EvaluationError(f"{p} missing")
        if not APP.is_dir():
            raise EvaluationError(f"{APP} was not delivered")
        context = VerificationContext(
            app=APP,
            data=DATA,
            gold=GOLD,
            here=HERE,
            output=OUTPUT,
            run=RUN,
            uid=UID,
            workers=processors(),
            build_timeout=BUILD_TIMEOUT,
            grade_timeout=GRADE_TIMEOUT,
            cua_timeout=CUA_TIMEOUT,
        )
        context.report["submission_network_blocked"] = block_network(UID)
        print(
            f"submission network blocked: {context.report['submission_network_blocked']}",
            flush=True,
        )
        nb = context.report["submission_network_blocked"]
        if not (
            nb.get("netns")
            or nb.get("nonet")
            or (nb.get("iptables") and nb.get("ip6tables"))
        ):
            raise EvaluationError(
                "cannot cut the submission's network: neither a network namespace, seccomp nonet, nor iptables"
            )
        result = verify(context)
        kill_user(UID)
        for c in result.checks:
            print(f"{c.requirement}: {c.status} - {c.explanation}", flush=True)
        raw_scores = {
            key: value for key, value in result.metrics.items() if key != "reward"
        }
        metrics = {**result.metrics, "seconds": round(time.time() - t0)}
        (OUTPUT / "report.json").write_text(
            json.dumps(report_of(context, result, None), indent=1)
        )
        (OUTPUT / "metrics.json").write_text(json.dumps(metrics, indent=1))
        (OUTPUT / "raw_scores.json").write_text(
            json.dumps(raw_scores, allow_nan=False) + "\n"
        )
        with open(RESERVE, "r+b") as f:
            f.write(
                json.dumps({"reward": result.metrics["reward"]})
                .encode()
                .ljust(4096, b" ")
            )
        RESERVE.rename(OUTPUT / "reward.json")
        print(json.dumps(metrics))
        return 0
    except Exception as e:  # noqa: BLE001 - failures at the task boundary void the reward
        for name in ("raw_scores.json", "reward.json", "reward.txt", ".reward.reserve"):
            (OUTPUT / name).unlink(missing_ok=True)
        (OUTPUT / "report.json").write_text(
            json.dumps(report_of(context, None, f"{type(e).__name__}: {e}"), indent=1)
        )
        print(f"evaluation error: {type(e).__name__}: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
