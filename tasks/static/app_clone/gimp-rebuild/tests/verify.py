"""Harbor verifier entry point for gimp-rebuild.

Runs as root with isolated unprivileged UIDs for the build (10001), parallel deterministic CLI
workers (10100..10115), and side-by-side desktop CUA session (10001 on nested Xephyr :2).
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # invoked via python -I

from verifier.contracts import EvaluationError, VerificationContext
from verifier.harness import (
    PER_RUN_RSS_BYTES,
    WORKER_UID_BASE,
    block_network,
    bounded_workers,
    clean_user_temp,
    kill_all_submission_users,
)
from verifier.runner import compute_reward, verify

APP = Path("/app/rebuild")
DATA = Path("/data")
GOLD = Path("/opt/gimp-gold")
OUTPUT = Path("/logs/verifier")
RUN = Path("/run/verifier")
UID = 10001
BUILD_TIMEOUT = 2 * 3600
GRADE_TIMEOUT = 3 * 3600
CUA_TIMEOUT = 3 * 3600 + 1800
PER_RUN_TIMEOUT = 120.0
RESERVE = OUTPUT / ".reward.reserve"


def _safe_str(obj: object) -> str:
    return str(obj).encode("utf-8", "replace").decode("utf-8")


def _write_atomic(dest: Path, text: str) -> None:
    tmp = dest.with_name(f".{dest.name}.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, dest)


def report_of(context: VerificationContext | None, result, error: str | None) -> dict:
    """Build serializable summary dictionary for /logs/verifier/report.json."""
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
    """Run full gimp-rebuild verification and atomically publish reward.json."""
    OUTPUT.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(OUTPUT, 0o700)
    shutil.rmtree(RUN, ignore_errors=True)
    RUN.mkdir(parents=True, exist_ok=True, mode=0o711)
    os.chmod(RUN, 0o711)
    (RUN / "tmp").mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(RUN / "tmp", 0o700)
    for name in (
        "raw_scores.json",
        "reward.json",
        "reward.txt",
        "metrics.json",
        "report.json",
    ):
        (OUTPUT / name).unlink(missing_ok=True)
    RESERVE.write_bytes(b" " * 4096)

    t0 = time.time()
    context: VerificationContext | None = None
    worker_uids: tuple[int, ...] = ()
    try:
        if os.geteuid() != 0:
            raise EvaluationError(
                "verifier must run as root to isolate submission under uid 10001"
            )
        for required in (
            DATA / "fixtures",
            GOLD / "bin" / "gimp-console",
            GOLD / "bin" / "gimp",
        ):
            if not required.exists():
                raise EvaluationError(f"required verifier input missing: {required}")
        if not APP.is_dir():
            # Treat missing/non-directory candidate deliverable as an empty/failed build (reward 0.0)
            # rather than an infrastructure abort.
            APP.unlink(missing_ok=True)
            APP.mkdir(parents=True, exist_ok=True)

        workers = bounded_workers(PER_RUN_RSS_BYTES)
        worker_uids = tuple(WORKER_UID_BASE + i for i in range(workers))
        all_uids = (UID, *worker_uids)
        net_status = block_network(all_uids)
        if not (
            net_status.get("netns")
            or net_status.get("nonet")
            or (net_status.get("iptables") and net_status.get("ip6tables"))
        ):
            raise EvaluationError(
                "cannot contain submission network: neither netns, seccomp nonet, nor iptables succeeded"
            )

        context = VerificationContext(
            app=APP,
            data=DATA,
            gold=GOLD,
            here=HERE,
            output=OUTPUT,
            run=RUN,
            uid=UID,
            worker_uids=worker_uids,
            workers=workers,
            build_timeout=BUILD_TIMEOUT,
            grade_timeout=GRADE_TIMEOUT,
            cua_timeout=CUA_TIMEOUT,
            per_run_timeout=PER_RUN_TIMEOUT,
            per_run_rss_bytes=PER_RUN_RSS_BYTES,
            report={
                "network_isolation": net_status,
                "workers": workers,
                "per_run_rss_bytes": PER_RUN_RSS_BYTES,
            },
        )

        def _persist_snapshot(stage_results, *, final: bool = False) -> None:
            det = (
                float(stage_results["cases"].metrics.get("deterministic", 0.0))
                if "cases" in stage_results
                else 0.0
            )
            ux = (
                float(stage_results["gui_rubric"].metrics.get("cua", 0.0))
                if "gui_rubric" in stage_results
                else 0.0
            )
            raw_score, reward = compute_reward(det, ux)
            fam_metrics = (
                {
                    k: float(v)
                    for k, v in stage_results["cases"].metrics.items()
                    if k.startswith("family/")
                }
                if "cases" in stage_results
                else {}
            )
            metrics = {
                "reward": reward,
                "raw_score": raw_score,
                "deterministic": det,
                "cua": ux,
                **fam_metrics,
            }
            raw_payload = {
                "raw_score": raw_score,
                "deterministic": det,
                "cua": ux,
                "reward": reward,
                "final": final,
                "families": {
                    k.removeprefix("family/"): v for k, v in fam_metrics.items()
                },
            }
            _write_atomic(
                OUTPUT / "raw_scores.json",
                json.dumps(raw_payload, indent=2, allow_nan=False) + "\n",
            )
            _write_atomic(
                OUTPUT / "metrics.json",
                json.dumps(metrics, indent=2, allow_nan=False) + "\n",
            )
            if final:
                with open(RESERVE, "r+b") as f:
                    f.write(
                        json.dumps({"reward": reward}, allow_nan=False)
                        .encode()
                        .ljust(4096, b" ")
                    )
                os.replace(RESERVE, OUTPUT / "reward.json")
                _write_atomic(OUTPUT / "reward.txt", f"{reward:.6f}\n")
            rep = dict(context.report)
            rep["error"] = None
            rep["final"] = final
            rep["elapsed_sec"] = round(time.time() - t0, 2)
            rep["metrics"] = metrics
            rep["passed"] = all(r.status == "passed" for r in stage_results.values())
            rep["checks"] = [
                {
                    "requirement": c.requirement,
                    "status": c.status,
                    "explanation": c.explanation,
                    "metrics": dict(c.metrics),
                }
                for c in stage_results.values()
            ]
            _write_atomic(OUTPUT / "report.json", json.dumps(rep, indent=2) + "\n")

        def _on_stage(name: str, stage_results) -> None:
            cr = stage_results[name]
            print(
                f"[verify] stage={name} status={cr.status} elapsed={time.time() - t0:.1f}s "
                f"({cr.explanation})",
                flush=True,
            )
            _persist_snapshot(stage_results, final=False)

        print(
            f"[verify] starting gimp-rebuild verification (workers={workers})",
            flush=True,
        )
        result = verify(context, on_stage_complete=_on_stage)
        _persist_snapshot({c.requirement: c for c in result.checks}, final=True)
        print(json.dumps(dict(result.metrics)), flush=True)
        return 0
    except EvaluationError as exc:
        RESERVE.unlink(missing_ok=True)
        for name in ("metrics.json", "raw_scores.json", "reward.json", "reward.txt"):
            (OUTPUT / name).unlink(missing_ok=True)
        rep = report_of(context, None, _safe_str(exc))
        rep["passed"] = False
        rep["elapsed_sec"] = round(time.time() - t0, 2)
        (OUTPUT / "report.json").write_text(
            json.dumps(rep, indent=2) + "\n", encoding="utf-8"
        )
        print(f"EvaluationError: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001
        RESERVE.unlink(missing_ok=True)
        for name in ("metrics.json", "raw_scores.json", "reward.json", "reward.txt"):
            (OUTPUT / name).unlink(missing_ok=True)
        rep = report_of(context, None, f"unexpected error: {_safe_str(exc)}")
        rep["passed"] = False
        rep["elapsed_sec"] = round(time.time() - t0, 2)
        (OUTPUT / "report.json").write_text(
            json.dumps(rep, indent=2) + "\n", encoding="utf-8"
        )
        print(f"Unexpected verifier error: {exc}", file=sys.stderr)
        return 3
    finally:
        kill_all_submission_users(UID, (*worker_uids, 10002))
        for u in (UID, 10002, *worker_uids):
            clean_user_temp(u)


if __name__ == "__main__":
    raise SystemExit(main())
