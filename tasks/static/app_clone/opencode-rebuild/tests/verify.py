"""Harbor verifier entry point for opencode-rebuild."""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from verifier.contracts import EvaluationError, VerificationContext  # noqa: E402
from verifier.harness import (  # noqa: E402
    block_external_network,
    kill_all_submission_users,
    processors,
)
from verifier.runner import verify  # noqa: E402

APP = Path("/app/rebuild")
DATA = Path("/data")
GOLD = Path("/opt/gold")
OUTPUT = Path("/logs/verifier")
RUN = Path("/run/verifier")
UID = 10001
BUILD_TIMEOUT = 2 * 3600
GRADE_TIMEOUT = 3 * 3600
CUA_TIMEOUT = 3 * 3600
RESERVE = OUTPUT / ".reward.reserve"


def _safe_str(obj: object) -> str:
    return str(obj).encode("utf-8", "replace").decode("utf-8")


def report_of(context: VerificationContext | None, result, error: str | None) -> dict:
    """Build a serializable summary dictionary for /logs/verifier/report.json."""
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
    """Run full opencode-rebuild verification and atomically commit reward.json."""
    OUTPUT.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(OUTPUT, 0o700)
    for name in ("raw_scores.json", "reward.json", "reward.txt", "metrics.json", "report.json"):
        (OUTPUT / name).unlink(missing_ok=True)
    RESERVE.write_bytes(b" " * 4096)
    t0 = time.time()
    context: VerificationContext | None = None
    try:
        if os.geteuid() != 0:
            raise EvaluationError("verifier must run as root to isolate submission under uid 10001")
        for required in (DATA / "cases" / "cases.json", GOLD / "bin" / "opencode"):
            if not required.exists():
                raise EvaluationError(f"required verifier input missing: {required}")
        if not APP.is_dir():
            raise EvaluationError(f"{APP} was not delivered")

        net_status = block_external_network()
        context = VerificationContext(
            app=APP,
            data=DATA,
            gold=GOLD,
            here=HERE,
            output=OUTPUT,
            run=RUN,
            uid=UID,
            workers=min(4, processors()),
            build_timeout=BUILD_TIMEOUT,
            grade_timeout=GRADE_TIMEOUT,
            cua_timeout=CUA_TIMEOUT,
            report={"network_isolation": net_status},
        )
        result = verify(context)
        raw_payload = {
            "raw_score": float(result.metrics["raw_score"]),
            "deterministic": float(result.metrics["deterministic"]),
            "cua": float(result.metrics["cua"]),
            "reward": float(result.metrics["reward"]),
            "families": {
                k.removeprefix("family/"): float(v)
                for k, v in result.metrics.items()
                if k.startswith("family/")
            },
        }
        (OUTPUT / "raw_scores.json").write_text(
            json.dumps(raw_payload, indent=2, allow_nan=False) + "\n",
            encoding="utf-8",
        )
        reward_str = json.dumps({"reward": float(result.metrics["reward"])}, allow_nan=False) + "\n"
        RESERVE.write_text(reward_str, encoding="utf-8")
        os.replace(RESERVE, OUTPUT / "reward.json")
        (OUTPUT / "reward.txt").write_text(f"{float(result.metrics['reward']):.6f}\n", encoding="utf-8")

        rep = report_of(context, result, None)
        rep["elapsed_sec"] = round(time.time() - t0, 2)
        (OUTPUT / "metrics.json").write_text(json.dumps(dict(result.metrics), indent=2, allow_nan=False) + "\n", encoding="utf-8")
        (OUTPUT / "report.json").write_text(json.dumps(rep, indent=2) + "\n", encoding="utf-8")
        return 0
    except EvaluationError as exc:
        RESERVE.unlink(missing_ok=True)
        for name in ("reward.json", "reward.txt"):
            (OUTPUT / name).unlink(missing_ok=True)
        rep = report_of(context, None, _safe_str(exc))
        rep["elapsed_sec"] = round(time.time() - t0, 2)
        (OUTPUT / "report.json").write_text(json.dumps(rep, indent=2) + "\n", encoding="utf-8")
        print(f"EvaluationError: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001
        RESERVE.unlink(missing_ok=True)
        for name in ("reward.json", "reward.txt"):
            (OUTPUT / name).unlink(missing_ok=True)
        rep = report_of(context, None, f"unexpected error: {_safe_str(exc)}")
        rep["elapsed_sec"] = round(time.time() - t0, 2)
        (OUTPUT / "report.json").write_text(json.dumps(rep, indent=2) + "\n", encoding="utf-8")
        print(f"Unexpected verifier error: {exc}", file=sys.stderr)
        return 3
    finally:
        kill_all_submission_users()


if __name__ == "__main__":
    raise SystemExit(main())
