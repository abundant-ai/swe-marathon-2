"""Harbor verifier entry point for qgis-rebuild.

Builds `/app/rebuild` offline as UID 10001, executes the deterministic GIS suite across
isolated worker UIDs with physical RSS and wall-clock limits, runs side-by-side Qt desktop
CUA sessions, and publishes `reward.json`, `raw_scores.json`, `metrics.json`, and `report.json`
to `/logs/verifier`.
"""

from __future__ import annotations

import json
import os
import pwd
import shutil
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # safe under python -I

from verifier.contracts import (
    CaseSpec,
    EvaluationError,
    VerificationContext,
    VerificationResult,
)
from verifier.limits import clean_user_temp, kill_user
from verifier.runner import verify

APP = Path("/app/rebuild")
DATASET = Path("/data/qgis-tests")
GOLD_BIN = Path("/opt/gold/bin")
OUTPUT = Path("/logs/verifier")
GRADE = Path("/var/lib/qgis-grade")
WORK = Path("/var/lib/qgis-work")
RESERVE = OUTPUT / ".reward.reserve"

UID = GID = 10001
WORKER_UID_BASE = 10100
MAX_WORKERS = 16
BUILD_TIMEOUT = 2 * 3600
VERIFIER_BUDGET = 34800  # 9h 40m internal budget inside 10h task.toml cap
PER_RUN_RSS_BYTES = 4 << 30  # 4 GiB physical RSS per candidate CLI invocation
AGGREGATE_RSS_BYTES = 24 << 30  # 24 GiB aggregate physical RSS across parallel workers


def processors() -> int:
    """CPUs available inside the container (cgroup v2 quota, else affinity)."""
    n = len(os.sched_getaffinity(0))
    try:
        quota, period = Path("/sys/fs/cgroup/cpu.max").read_text().split()
        if quota != "max":
            n = min(n, max(1, int(quota) // int(period)))
    except (OSError, ValueError):
        pass
    return max(1, n)


def discover_worker_uids(max_count: int) -> tuple[tuple[int, int], ...]:
    """Return configured worker (uid, gid) pairs starting at WORKER_UID_BASE."""
    pairs: list[tuple[int, int]] = []
    for i in range(max_count):
        u = WORKER_UID_BASE + i
        try:
            pw = pwd.getpwuid(u)
            pairs.append((pw.pw_uid, pw.pw_gid))
        except KeyError:
            break
    return tuple(pairs) or ((UID, GID),)


def load_cases(dataset: Path) -> tuple[CaseSpec, ...]:
    """Load and validate deterministic cases from `<dataset>/manifest.json`."""
    manifest_path = dataset / "manifest.json"
    if not manifest_path.is_file():
        raise EvaluationError(f"dataset manifest missing: {manifest_path}")
    raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    items = raw.get("cases")
    if not isinstance(items, list) or not items:
        raise EvaluationError("dataset manifest has no cases")

    cases: list[CaseSpec] = []
    seen: set[str] = set()
    for item in items:
        cid = str(item["case_id"])
        if cid in seen:
            raise EvaluationError(f"duplicate case_id in manifest: {cid}")
        seen.add(cid)
        cases.append(
            CaseSpec(
                case_id=cid,
                family=str(item["family"]),
                kind=str(item.get("kind", "qgis_process")),
                argv=tuple(str(a) for a in item["argv"]),
                input_dir=str(item["input_dir"]),
                expected_dir=str(item["expected_dir"]),
                expected_exit=int(item.get("expected_exit", 0)),
                timeout_sec=float(item.get("timeout_sec", 120.0)),
                checks=tuple(item.get("checks", ())),
                env=dict(item.get("env", {})),
                description=str(item.get("description", "")),
                requires_cases=tuple(str(r) for r in item.get("requires_cases", ())),
                stdin_text=(
                    str(item["stdin_text"]) if item.get("stdin_text") is not None else None
                ),
                allowed_exits=tuple(int(x) for x in item.get("allowed_exits", ())),
                needs_display=bool(item.get("needs_display", False)),
            )
        )
    return tuple(cases)


def publish_results(
    output: Path,
    context: VerificationContext | None,
    result: VerificationResult | None,
    error: str | None,
    elapsed_sec: float,
) -> None:
    """Publish reward.json (via pre-reserved atomic rename), raw_scores.json, metrics.json, report.json."""
    report: dict = {"error": error, "seconds": round(elapsed_sec, 1)}
    if result is not None and context is not None:
        report |= {
            "passed": result.passed,
            "metrics": dict(result.metrics),
            "checks": [
                {
                    "requirement": c.requirement,
                    "status": c.status,
                    "explanation": c.explanation,
                    "metrics": dict(c.metrics),
                }
                for c in result.checks
            ],
            "families": context.family_scores,
            "cases": context.case_outcomes,
        }

    if result is not None and error is None:
        reward_payload = json.dumps({"reward": result.metrics["reward"]}).encode("utf-8")
        if RESERVE.is_file():
            with RESERVE.open("r+b") as f:
                f.write(reward_payload.ljust(4096, b" "))
            RESERVE.rename(output / "reward.json")
        else:
            (output / "reward.json").write_bytes(reward_payload + b"\n")

        raw_scores = {k: v for k, v in result.metrics.items() if k != "reward"}
        metrics = {**dict(result.metrics), "seconds": round(elapsed_sec, 1)}
        for fname, body in (
            ("raw_scores.json", json.dumps(raw_scores, allow_nan=False) + "\n"),
            ("metrics.json", json.dumps(metrics, indent=1) + "\n"),
            ("report.json", json.dumps(report, indent=1) + "\n"),
        ):
            try:
                (output / fname).write_text(body, encoding="utf-8")
            except OSError as exc:
                print(f"warning: could not write {fname}: {exc}", file=sys.stderr)
    else:
        for name in ("raw_scores.json", "reward.json", "reward.txt", ".reward.reserve"):
            (output / name).unlink(missing_ok=True)
        try:
            (output / "report.json").write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
        except OSError as exc:
            print(f"warning: could not write error report.json: {exc}", file=sys.stderr)


def main() -> int:
    """Execute the full verification pipeline and return 0 on graded run, 1 on evaluation error."""
    OUTPUT.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(OUTPUT, 0o700)
    shutil.rmtree(GRADE, ignore_errors=True)
    GRADE.mkdir(parents=True, mode=0o700)
    os.chmod(GRADE, 0o700)
    (GRADE / "tmp").mkdir(parents=True, mode=0o700)
    os.chmod(GRADE / "tmp", 0o700)
    shutil.rmtree(WORK, ignore_errors=True)
    WORK.mkdir(parents=True, mode=0o711)
    os.chmod(WORK, 0o711)
    for name in ("raw_scores.json", "reward.json", "reward.txt", "metrics.json"):
        (OUTPUT / name).unlink(missing_ok=True)
    RESERVE.write_bytes(b" " * 4096)

    t0 = time.monotonic()
    context: VerificationContext | None = None
    try:
        if os.geteuid() != 0:
            raise EvaluationError("verifier must run as root for candidate UID isolation")
        for priv_dir in ("/opt/cmp", "/opt/cua-venv", "/opt/gold", "/data", "/tests"):
            if os.path.isdir(priv_dir):
                os.chmod(priv_dir, 0o700)
        if not APP.is_dir():
            raise EvaluationError(f"{APP} was not delivered")
        if not DATASET.is_dir():
            raise EvaluationError(f"{DATASET} missing")

        workers = min(processors(), MAX_WORKERS)
        worker_uids = discover_worker_uids(workers)
        run_cua = os.environ.get("QGIS_CUA", "on").strip().lower() != "off"

        context = VerificationContext(
            app=APP,
            dataset=DATASET,
            gold_bin=GOLD_BIN,
            cases=load_cases(DATASET),
            output=OUTPUT,
            work=WORK,
            uid=UID,
            gid=GID,
            workers=min(workers, len(worker_uids)),
            worker_uids=worker_uids,
            build_timeout=BUILD_TIMEOUT,
            per_run_rss_bytes=PER_RUN_RSS_BYTES,
            aggregate_rss_bytes=AGGREGATE_RSS_BYTES,
            deadline=t0 + VERIFIER_BUDGET,
            run_cua=run_cua,
        )
        result = verify(context)
        publish_results(OUTPUT, context, result, None, time.monotonic() - t0)
        print(json.dumps(dict(result.metrics)))
        return 0
    except Exception as exc:  # noqa: BLE001
        publish_results(OUTPUT, context, None, f"{type(exc).__name__}: {exc}", time.monotonic() - t0)
        print(f"evaluation error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    finally:
        if os.geteuid() == 0:
            for u in (UID, *(u for u, _ in discover_worker_uids(MAX_WORKERS))):
                try:
                    kill_user(u)
                except Exception:
                    pass
                clean_user_temp(u)


if __name__ == "__main__":
    raise SystemExit(main())
