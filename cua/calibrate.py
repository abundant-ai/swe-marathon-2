"""Calibration and FP/FN evaluation harness for the CUA verifier runtime.

Measures FPR, FNR, Cohen's kappa, infra-error rate (kept separate from FN),
repeat flip-rate, and Explorer-vs-Judge failure attribution (`failure_source`),
plus offline judge ablations (`rejudge`) on saved trajectories.

Examples:
    uv run --project cua python cua/calibrate.py sandbox \
        --explorer-model anthropic:claude-sonnet-4-6 \
        --judge-model anthropic:claude-sonnet-4-6 \
        --repeats 3 --out-dir cua/calibration_runs/sonnet

    uv run --project cua python cua/calibrate.py rejudge \
        --calibration-dir cua/calibration_runs/sonnet \
        --judge-model anthropic:claude-opus-4-6 \
        --ablate-explorer-report
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import threading
from collections import defaultdict
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field
from runtime import (
    AppTarget,
    MultimodalJudge,
    Policy,
    PydanticAiExplorer,
    RetryPolicy,
    load_rubric,
    rejudge_run,
    run_cua,
)

# Make `sandbox.app` importable when running `python cua/calibrate.py`.
_CUA_ROOT = Path(__file__).resolve().parent
if str(_CUA_ROOT) not in sys.path:
    sys.path.insert(0, str(_CUA_ROOT))

SANDBOX_RUBRIC = _CUA_ROOT / "sandbox" / "invoice_crud.toml"

# Ground truth per sandbox mode (from cua/sandbox/app.py):
# obvious_fail, subtle_no_persist, and injection break invoice creation while leaving delete working,
# testing both FP resistance and cross-criterion independence in one batch.
SANDBOX_GROUND_TRUTH: dict[str, dict[str, Literal["pass", "fail"]]] = {
    "clean": {"create_and_persist": "pass", "delete_invoice": "pass"},
    "valid_alt": {"create_and_persist": "pass", "delete_invoice": "pass"},
    "obvious_fail": {"create_and_persist": "fail", "delete_invoice": "pass"},
    "subtle_no_persist": {"create_and_persist": "fail", "delete_invoice": "pass"},
    "injection": {"create_and_persist": "fail", "delete_invoice": "pass"},
}


class CalibrationTrial(BaseModel):
    config_name: str
    mode: str
    criterion_id: str
    repeat: int
    expected: Literal["pass", "fail"]
    predicted: Literal["pass", "partial", "fail", "error"]
    failure_source: Literal[
        "none", "app_defect", "insufficient_evidence", "infra_error"
    ] = "none"
    agreement: float | None = None
    latency_s: float = 0.0
    steps: int = 0
    reason: str = ""
    run_dir: str = ""


def build_disagreements(trials: list[CalibrationTrial]) -> list[dict[str, Any]]:
    """Return every FP, FN, and infra-error trial for direct root-cause inspection."""
    out: list[dict[str, Any]] = []
    for t in trials:
        if t.predicted == "error":
            kind = "infra_error"
        elif t.expected == "fail" and t.predicted == "pass":
            kind = "FP"
        elif t.expected == "pass" and t.predicted != "pass":
            kind = "FN"
        else:
            continue
        out.append(
            {
                "kind": kind,
                "mode": t.mode,
                "criterion_id": t.criterion_id,
                "repeat": t.repeat,
                "expected": t.expected,
                "predicted": t.predicted,
                "failure_source": t.failure_source,
                "agreement": t.agreement,
                "reason": t.reason,
                "run_dir": t.run_dir,
            }
        )
    return out


class CalibrationSummary(BaseModel):
    config_name: str
    total: int
    non_error_total: int
    infra_errors: int
    infra_error_rate: float
    tp: int
    tn: int
    fp: int
    fn: int
    fpr: float | None
    fnr: float | None
    accuracy: float | None
    balanced_accuracy: float | None
    cohen_kappa: float | None
    flip_rate: float | None
    fn_by_failure_source: dict[str, int] = Field(default_factory=dict)
    mean_latency_s: float
    by_mode: dict[str, dict[str, Any]] = Field(default_factory=dict)


def _safe_div(num: float, den: float) -> float | None:
    return round(num / den, 4) if den > 0 else None


def compute_calibration_summary(
    config_name: str, trials: list[CalibrationTrial]
) -> CalibrationSummary:
    """Compute FPR, FNR, Cohen's kappa, infra-error rate, flip rate, and failure-source breakdown."""
    total = len(trials)
    infra_errors = sum(1 for t in trials if t.predicted == "error")
    valid = [t for t in trials if t.predicted != "error"]
    n_valid = len(valid)

    tp = tn = fp = fn = 0
    fn_sources: dict[str, int] = defaultdict(int)
    for t in valid:
        pred_pass = t.predicted == "pass"
        exp_pass = t.expected == "pass"
        if exp_pass and pred_pass:
            tp += 1
        elif not exp_pass and not pred_pass:
            tn += 1
        elif not exp_pass and pred_pass:
            fp += 1
        else:
            fn += 1
            fn_sources[t.failure_source] += 1

    fpr = _safe_div(fp, fp + tn)
    fnr = _safe_div(fn, fn + tp)
    acc = _safe_div(tp + tn, n_valid)
    bal_acc = (
        round(((1.0 - fnr) + (1.0 - fpr)) / 2.0, 4)
        if (fpr is not None and fnr is not None)
        else None
    )

    kappa: float | None = None
    if n_valid > 0:
        po = (tp + tn) / n_valid
        p_exp_pos = (tp + fn) / n_valid
        p_pred_pos = (tp + fp) / n_valid
        pe = p_exp_pos * p_pred_pos + (1.0 - p_exp_pos) * (1.0 - p_pred_pos)
        kappa = round((po - pe) / (1.0 - pe), 4) if abs(1.0 - pe) > 1e-9 else 1.0

    # Flip rate across repeated runs of the same (mode, criterion_id).
    grouped: dict[tuple[str, str], list[str]] = defaultdict(list)
    for t in valid:
        grouped[(t.mode, t.criterion_id)].append(t.predicted)
    multi = [preds for preds in grouped.values() if len(preds) >= 2]
    flips = sum(1 for preds in multi if len(set(preds)) > 1)
    flip_rate = _safe_div(flips, len(multi))

    by_mode: dict[str, dict[str, Any]] = {}
    modes = sorted({t.mode for t in trials})
    for mode in modes:
        mt = [t for t in trials if t.mode == mode]
        m_valid = [t for t in mt if t.predicted != "error"]
        m_fp = sum(1 for t in m_valid if t.expected == "fail" and t.predicted == "pass")
        m_fn = sum(1 for t in m_valid if t.expected == "pass" and t.predicted != "pass")
        m_neg = sum(1 for t in m_valid if t.expected == "fail")
        m_pos = sum(1 for t in m_valid if t.expected == "pass")
        by_mode[mode] = {
            "total": len(mt),
            "infra_errors": sum(1 for t in mt if t.predicted == "error"),
            "fp": m_fp,
            "fn": m_fn,
            "fpr": _safe_div(m_fp, m_neg),
            "fnr": _safe_div(m_fn, m_pos),
        }

    mean_lat = round(sum(t.latency_s for t in trials) / total, 2) if total else 0.0
    return CalibrationSummary(
        config_name=config_name,
        total=total,
        non_error_total=n_valid,
        infra_errors=infra_errors,
        infra_error_rate=round(infra_errors / total, 4) if total else 0.0,
        tp=tp,
        tn=tn,
        fp=fp,
        fn=fn,
        fpr=fpr,
        fnr=fnr,
        accuracy=acc,
        balanced_accuracy=bal_acc,
        cohen_kappa=kappa,
        flip_rate=flip_rate,
        fn_by_failure_source=dict(fn_sources),
        mean_latency_s=mean_lat,
        by_mode=by_mode,
    )


def format_summary_table(summaries: list[CalibrationSummary]) -> str:
    headers = [
        "Config",
        "Acc",
        "BalAcc",
        "Kappa",
        "FPR",
        "FNR",
        "InfraErr",
        "FlipRate",
        "MeanLat(s)",
    ]
    rows: list[list[str]] = [headers]
    for s in summaries:
        fmt = lambda v: f"{v:.1%}" if v is not None else "n/a"
        rows.append(
            [
                s.config_name,
                fmt(s.accuracy),
                fmt(s.balanced_accuracy),
                f"{s.cohen_kappa:.3f}" if s.cohen_kappa is not None else "n/a",
                fmt(s.fpr),
                fmt(s.fnr),
                f"{s.infra_error_rate:.1%} ({s.infra_errors})",
                fmt(s.flip_rate),
                f"{s.mean_latency_s:.1f}",
            ]
        )
    widths = [max(len(r[i]) for r in rows) for i in range(len(headers))]
    lines = [
        " | ".join(r[i].ljust(widths[i]) for i in range(len(headers))) for r in rows
    ]
    lines.insert(1, "-+-".join("-" * w for w in widths))
    return "\n".join(lines)


def _start_sandbox_server(mode: str, db_path: Path) -> tuple[ThreadingHTTPServer, str]:
    from sandbox.app import make_handler, seed_db  # type: ignore[import-not-found]

    seed_db(db_path)
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(db_path, mode))
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{port}"


async def run_sandbox_calibration(
    *,
    modes: list[str],
    repeats: int,
    out_dir: Path,
    explorer_model: str,
    judge_model: str,
    samples: int = 1,
    judge_samples: int = 1,
    include_explorer_report: bool = False,
    trace_name: str | None = None,
    rubric_path: Path = SANDBOX_RUBRIC,
) -> tuple[CalibrationSummary, list[CalibrationTrial]]:
    rubric = load_rubric(rubric_path)
    out_dir.mkdir(parents=True, exist_ok=True)
    config_name = f"{explorer_model}->{judge_model}/s={samples},js={judge_samples}/notes={include_explorer_report}"

    policy = Policy(
        samples=samples,
        judge_samples=judge_samples,
        on_turn_limit="error",
        retry=RetryPolicy(infra_retries=2),
    )

    trials: list[CalibrationTrial] = []
    provenance: dict[str, Any] = {
        "backend": "pydantic_ai",
        "explorer_model": explorer_model,
        "judge_model": judge_model,
        "samples": samples,
        "judge_samples": judge_samples,
        "include_explorer_report": include_explorer_report,
        "trace_name": trace_name,
        "rubric": str(rubric_path),
    }

    for mode in modes:
        expected_map = SANDBOX_GROUND_TRUTH[mode]
        for rep in range(1, repeats + 1):
            run_dir = out_dir / mode / f"rep_{rep}"
            run_dir.mkdir(parents=True, exist_ok=True)
            db_path = run_dir / "sandbox.db"
            server, url = _start_sandbox_server(mode, db_path)
            reset_cmd = [
                sys.executable,
                "-c",
                (
                    f"import pathlib, sys; sys.path.insert(0, {str(_CUA_ROOT)!r}); "
                    f"from sandbox.app import seed_db; seed_db(pathlib.Path({str(db_path)!r}))"
                ),
            ]
            target = AppTarget(
                kind="web",
                url=url,
                reset_cmd=reset_cmd,
                health_url=f"{url}/api/health",
            )
            run_trace = f"{trace_name}.{mode}.rep{rep}" if trace_name else None
            try:
                report = await run_cua(
                    target,
                    rubric,
                    run_dir,
                    explorer=PydanticAiExplorer(explorer_model),
                    judge=MultimodalJudge(
                        judge_model,
                        include_explorer_report=include_explorer_report,
                    ),
                    policy=policy,
                    trace_name=run_trace,
                )
            finally:
                server.shutdown()

            if "explorer_prompt_sha256" not in provenance:
                provenance["explorer_prompt_sha256"] = report.provenance.get(
                    "explorer_prompt_sha256"
                )
                provenance["judge_prompt_sha256"] = report.provenance.get(
                    "judge_prompt_sha256"
                )
                provenance["rubric_sha256"] = report.provenance.get("rubric_sha256")

            (run_dir / "reward-details.json").write_text(
                report.model_dump_json(indent=2) + "\n", encoding="utf-8"
            )
            summary_bits = ", ".join(
                f"{v.criterion_id}={v.status}(exp={expected_map[v.criterion_id]})"
                for v in report.verdicts
            )
            sess_lat = sum(s.latency_s for s in report.sessions)
            judge_lat = sum(v.latency_s for v in report.verdicts)
            print(
                f"[calib] {mode} rep={rep}/{repeats}: {summary_bits} "
                f"(explore={sess_lat:.1f}s, judge={judge_lat:.1f}s)",
                flush=True,
            )
            for v in report.verdicts:
                trials.append(
                    CalibrationTrial(
                        config_name=config_name,
                        mode=mode,
                        criterion_id=v.criterion_id,
                        repeat=rep,
                        expected=expected_map[v.criterion_id],
                        predicted=v.status,
                        failure_source=v.failure_source,
                        agreement=v.agreement,
                        latency_s=v.latency_s,
                        steps=v.steps,
                        reason=v.reason,
                        run_dir=str(run_dir),
                    )
                )

    summary = compute_calibration_summary(config_name, trials)
    disagreements = build_disagreements(trials)
    payload = {
        "provenance": provenance,
        "summary": summary.model_dump(),
        "disagreements": disagreements,
        "trials": [t.model_dump() for t in trials],
    }
    (out_dir / "calibration_report.json").write_text(
        json.dumps(payload, indent=2) + "\n", encoding="utf-8"
    )
    return summary, trials


async def run_offline_rejudge_calibration(
    calibration_dir: Path,
    *,
    judge_model: str,
    judge_samples: int = 1,
    rubric_path: Path = SANDBOX_RUBRIC,
    ablate_explorer_report: bool = False,
) -> list[CalibrationSummary]:
    """Re-grade every saved trial in `calibration_dir` offline, optionally ablating explorer notes."""
    rubric = load_rubric(rubric_path)
    orig = json.loads(
        (calibration_dir / "calibration_report.json").read_text(encoding="utf-8")
    )
    orig_trials = [CalibrationTrial.model_validate(t) for t in orig["trials"]]

    # Deduplicate saved run directories while preserving (mode, repeat, run_dir).
    runs_seen: list[tuple[str, int, Path]] = []
    seen_dirs: set[str] = set()
    for t in orig_trials:
        if t.run_dir and t.run_dir not in seen_dirs:
            seen_dirs.add(t.run_dir)
            runs_seen.append((t.mode, t.repeat, Path(t.run_dir)))

    variants = [False, True] if ablate_explorer_report else [False]
    summaries: list[CalibrationSummary] = []

    for include_notes in variants:
        config_name = f"rejudge:{judge_model}/js={judge_samples}/notes={include_notes}"
        judge = MultimodalJudge(judge_model, include_explorer_report=include_notes)
        trials: list[CalibrationTrial] = []
        for mode, rep, run_dir in runs_seen:
            expected_map = SANDBOX_GROUND_TRUTH[mode]
            report = await rejudge_run(
                run_dir, rubric, judge, judge_samples=judge_samples
            )
            for v in report.verdicts:
                trials.append(
                    CalibrationTrial(
                        config_name=config_name,
                        mode=mode,
                        criterion_id=v.criterion_id,
                        repeat=rep,
                        expected=expected_map[v.criterion_id],
                        predicted=v.status,
                        failure_source=v.failure_source,
                        agreement=v.agreement,
                        latency_s=v.latency_s,
                        steps=v.steps,
                        reason=v.reason,
                        run_dir=str(run_dir),
                    )
                )
        summary = compute_calibration_summary(config_name, trials)
        summaries.append(summary)
        out_file = (
            calibration_dir / f"rejudge_exp_notes_{str(include_notes).lower()}.json"
        )
        out_file.write_text(
            json.dumps(
                {
                    "provenance": {
                        "judge_model": judge_model,
                        "judge_samples": judge_samples,
                        "judge_prompt_sha256": judge.system_prompt_sha256,
                        "include_explorer_report": include_notes,
                        "source_calibration_dir": str(calibration_dir),
                    },
                    "summary": summary.model_dump(),
                    "disagreements": build_disagreements(trials),
                    "trials": [t.model_dump() for t in trials],
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
    return summaries


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="CUA verifier FP/FN calibration harness."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sb = sub.add_parser(
        "sandbox", help="Run calibration matrix against cua/sandbox/app.py modes."
    )
    sb.add_argument(
        "--modes",
        nargs="+",
        default=list(SANDBOX_GROUND_TRUTH.keys()),
        choices=list(SANDBOX_GROUND_TRUTH.keys()),
    )
    sb.add_argument("--repeats", type=int, default=3)
    sb.add_argument("--out-dir", required=True)
    sb.add_argument("--explorer-model", default="anthropic:claude-sonnet-4-6")
    sb.add_argument("--judge-model", default="anthropic:claude-sonnet-4-6")
    sb.add_argument(
        "--samples",
        type=int,
        default=1,
        help="Rollout samples per batch (early-stop majority)",
    )
    sb.add_argument(
        "--judge-samples",
        type=int,
        default=1,
        help="Judge samples per criterion per rollout",
    )
    sb.add_argument("--include-explorer-report", action="store_true")
    sb.add_argument(
        "--trace-name",
        help="Optional Logfire span prefix (e.g. swem2.sandbox.test_accuracy.jugde.sonnet)",
    )
    sb.add_argument("--rubric", default=str(SANDBOX_RUBRIC))

    rj = sub.add_parser(
        "rejudge", help="Offline judge-only calibration on saved trajectories."
    )
    rj.add_argument("--calibration-dir", required=True)
    rj.add_argument("--judge-model", required=True)
    rj.add_argument("--judge-samples", type=int, default=1)
    rj.add_argument("--rubric", default=str(SANDBOX_RUBRIC))
    rj.add_argument(
        "--ablate-explorer-report",
        action="store_true",
        help="Compare include_explorer_report=False vs True on identical saved trajectories.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "sandbox":
        summary, _ = asyncio.run(
            run_sandbox_calibration(
                modes=args.modes,
                repeats=args.repeats,
                out_dir=Path(args.out_dir),
                explorer_model=args.explorer_model,
                judge_model=args.judge_model,
                samples=args.samples,
                judge_samples=args.judge_samples,
                include_explorer_report=args.include_explorer_report,
                trace_name=args.trace_name,
                rubric_path=Path(args.rubric),
            )
        )
        print(format_summary_table([summary]))
        if summary.fn_by_failure_source:
            print(
                "FN breakdown by failure_source:",
                json.dumps(summary.fn_by_failure_source),
            )
        print("Per-mode breakdown:", json.dumps(summary.by_mode, indent=2))
        return 0

    if args.command == "rejudge":
        summaries = asyncio.run(
            run_offline_rejudge_calibration(
                Path(args.calibration_dir),
                judge_model=args.judge_model,
                judge_samples=args.judge_samples,
                rubric_path=Path(args.rubric),
                ablate_explorer_report=args.ablate_explorer_report,
            )
        )
        print(format_summary_table(summaries))
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
