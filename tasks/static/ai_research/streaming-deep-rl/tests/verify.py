"""Harbor entry point: build the verification context and write the reward files."""

from __future__ import annotations

import json
import os
import sys
import traceback
from pathlib import Path

os.environ["PATH"] = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
os.environ.setdefault("JAX_PLATFORMS", "cpu")
os.environ.setdefault(
    "XLA_FLAGS", "--xla_cpu_multi_thread_eigen=false intra_op_parallelism_threads=1"
)
os.environ.setdefault("OMP_NUM_THREADS", "1")

TESTS = Path(__file__).resolve().parent
TRUSTED = Path(os.environ.get("STREAM_TRUSTED_ROOT", "/opt/trusted"))
sys.path.insert(0, str(TESTS))
sys.path.insert(0, str(TRUSTED))

from verifier.config import load_config
from verifier.contracts import EvaluationError, VerificationContext
from verifier.runner import verify


def main() -> int:
    """Run the verifier and map its result to reward files.

    Returns:
        Zero when the evaluation completed, whatever the submission's result;
        one when the evaluation itself failed, in which case no reward file is
        left behind.
    """
    output = Path(os.environ.get("STREAM_OUTPUT", "/logs/verifier"))
    output.mkdir(parents=True, exist_ok=True, mode=0o700)
    for name in ("reward.json", "reward.txt", "score_raw.json"):
        (output / name).unlink(missing_ok=True)
    try:
        if os.geteuid() == 0:
            TESTS.chmod(0o700)
        config = load_config(
            Path(os.environ.get("STREAM_CONFIG", TESTS / "private" / "eval.json"))
        )
        context = VerificationContext(
            app_root=Path(os.environ.get("STREAM_APP_ROOT", "/app")),
            trusted_root=TRUSTED,
            output=output,
            config=config,
            # A salt in the private settings fixes the seeds and operating conditions, so every
            # submission is graded on the same runs; without one each evaluation draws its own.
            salt=config.salt or os.urandom(16).hex(),
        )
        result = verify(context)
    except EvaluationError as error:
        (output / "evaluation-error.txt").write_text(
            f"{error}\n{traceback.format_exc()}"
        )
        print(f"evaluation error: {error}", file=sys.stderr)
        return 1
    except Exception as error:  # noqa: BLE001 - an unexpected verifier fault is an evaluation error
        (output / "evaluation-error.txt").write_text(
            f"unexpected: {error}\n{traceback.format_exc()}"
        )
        print(f"evaluation error: {error}", file=sys.stderr)
        return 1
    report = {
        "passed": result.passed,
        "metrics": dict(result.metrics),
        "checks": [
            {
                "requirement": c.requirement,
                "status": c.status,
                "explanation": c.explanation,
                "measurements": c.measurements,
            }
            for c in result.checks
        ],
    }
    (output / "report.json").write_text(json.dumps(report, indent=2))
    reward = float(result.metrics["reward"])
    (output / "reward.json").write_text(
        json.dumps({"reward": reward, "score_raw": float(result.metrics["score_raw"])})
    )
    (output / "reward.txt").write_text(f"{reward}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
