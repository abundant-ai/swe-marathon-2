"""Harbor verifier entry point for godot-rebuild."""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from verifier.contracts import EvaluationError, VerificationContext
from verifier.harness import block_network, kill_user, processors
from verifier.runner import verify

APP = Path("/app/rebuild")
DATA = Path("/data")
GOLD = Path("/opt/gold")
OUTPUT = Path("/logs/verifier")
RUN = Path("/run/verifier")
UID = 10001
COMPARE_UID = 10002
STOCK_PROBE_UID = 10006
SUB_WORKER_UIDS = (10001, 10003, 10004, 10005)
BUILD_TIMEOUT = 2 * 3600
GRADE_TIMEOUT = 3 * 3600
CUA_TIMEOUT = 3 * 3600
TOTAL_TIMEOUT = float(os.environ.get("GODOT_VERIFY_TOTAL_TIMEOUT_S", str(9 * 3600)))
REPORT_RESERVE = 300.0
RESERVE = OUTPUT / ".reward.reserve"


def _safe_str(s: object) -> str:
    return str(s).encode("utf-8", "replace").decode("utf-8")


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
    OUTPUT.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(OUTPUT, 0o700)
    for name in ("raw_scores.json", "reward.json", "reward.txt", "metrics.json"):
        (OUTPUT / name).unlink(missing_ok=True)
    RESERVE.write_bytes(b" " * 4096)
    t0 = time.time()
    context = None
    try:
        if os.geteuid() != 0:
            raise EvaluationError("verifier must run as root to isolate submission under uid 10001")
        for p in (DATA / "cases/cases.json", DATA / "gdsuite", GOLD / "bin/godot"):
            if not p.exists():
                raise EvaluationError(f"required verifier input missing: {p}")
        if not APP.is_dir():
            raise EvaluationError(f"{APP} was not delivered")

        overall_deadline = time.monotonic() + max(1.0, TOTAL_TIMEOUT - REPORT_RESERVE)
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
            overall_deadline=overall_deadline,
        )
        nb = block_network(UID)
        for wuid in (*SUB_WORKER_UIDS[1:], COMPARE_UID, STOCK_PROBE_UID):
            wnb = block_network(wuid)
            for k in ("iptables", "ip6tables", "netns"):
                nb[k] = bool(nb.get(k) and wnb.get(k))
        context.report["submission_network_blocked"] = nb
        print(f"submission network blocked: {nb}", flush=True)
        if not (nb.get("netns") or (nb.get("iptables") and nb.get("ip6tables"))):
            raise EvaluationError("cannot block submission network: neither netns nor iptables available")

        result = verify(context)
        for c in result.checks:
            print(_safe_str(f"{c.requirement}: {c.status} - {c.explanation}"), flush=True)

        # Commit reserved reward.json FIRST so auxiliary log ENOSPC can never lose a valid reward
        raw_scores = {k: v for k, v in result.metrics.items() if k != "reward"}
        metrics = {**result.metrics, "seconds": round(time.time() - t0)}
        with open(RESERVE, "r+b") as f:
            f.write(json.dumps({"reward": result.metrics["reward"]}, allow_nan=False).encode().ljust(4096, b" "))
        RESERVE.rename(OUTPUT / "reward.json")
        (OUTPUT / "raw_scores.json").write_text(json.dumps(raw_scores, allow_nan=False) + "\n")
        try:
            (OUTPUT / "metrics.json").write_text(json.dumps(metrics, indent=1))
            (OUTPUT / "report.json").write_text(
                _safe_str(json.dumps(report_of(context, result, None), indent=1))
            )
        except OSError as log_err:
            print(f"warning: could not write auxiliary verifier logs: {log_err}", file=sys.stderr)
        print(_safe_str(json.dumps(metrics)))
        return 0
    except Exception as e:  # noqa: BLE001
        if not (OUTPUT / "reward.json").is_file():
            for name in ("raw_scores.json", "reward.json", "reward.txt", ".reward.reserve"):
                (OUTPUT / name).unlink(missing_ok=True)
        try:
            (OUTPUT / "report.json").write_text(
                _safe_str(json.dumps(report_of(context, None, f"{type(e).__name__}: {e}"), indent=1))
            )
        except OSError:
            pass
        print(_safe_str(f"evaluation error: {type(e).__name__}: {e}"), file=sys.stderr)
        return 1
    finally:
        for wuid in (*SUB_WORKER_UIDS, COMPARE_UID, STOCK_PROBE_UID):
            try:
                kill_user(wuid)
            except OSError as cleanup_err:
                print(f"warning: failed to reap uid {wuid}: {cleanup_err}", file=sys.stderr)


if __name__ == "__main__":
    raise SystemExit(main())
