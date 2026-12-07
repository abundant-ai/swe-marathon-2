"""Run the reference learners on every private case and store their best results.

    python scripts/calibrate_references.py                 # all cases, writes tests/private/reference_results.json
    python scripts/calibrate_references.py --only accuracy-relay-1 --dry-run
    python scripts/calibrate_references.py --learner oracle --dry-run   # the oracle in solution/, in-process

Each reference runs with its default step size and with a quarter of it
(``--alphas``), on the case's own instance and seeds, through the same
measurement code the verifier uses. Per case and per quantity the best
configuration is kept, so the bar is the best reference tuned on that very
case, which is stricter than tuning on separate instances. Results are
written per case with a digest of the case and a summary of the exact
quantities. Runs are single-threaded; set the BLAS thread variables to 1.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "common"), str(ROOT / "tests")]

from coop_lab import exact  # noqa: E402
from coop_lab.instances import materialize  # noqa: E402
from coop_lab.policies import uniform_policy  # noqa: E402
from coop_lab.references import CONTROL_REFERENCES, REFERENCES, make_reference  # noqa: E402
from verifier.cases import Case, load_cases  # noqa: E402
from verifier.config import load_config  # noqa: E402
from verifier.contracts import VerificationContext  # noqa: E402
from verifier.local import local_opener  # noqa: E402
from verifier.runs import (build_probes, probe_truth, run_control_case, run_evaluation_case,  # noqa: E402
                           team_return)
from verifier.scoring import curve_area  # noqa: E402

KEYS = ("shapley", "counterfactual", "value")


def calibration_context(cases: tuple[Case, ...]) -> VerificationContext:
    """A context with no time limits, for trusted in-process runs."""
    limits, scoring, judge = load_config()
    limits = replace(limits, steps_per_second=1e-6, workers=1)
    here = ROOT / "experiment"
    return VerificationContext(app=here, library=ROOT / "common", worker=here, private=here, output=here,
                               scratch=here, sandbox_users=(), learner_python=Path(sys.executable), limits=limits,
                               scoring=scoring, judge=judge, judges_enabled=False, cases=cases, references={})


def factory(name: str, alpha_scale: float):
    """A learner factory for a reference name (or ``oracle``) and a step-size multiplier."""
    if name == "oracle":
        sys.path.insert(0, str(ROOT / "solution" / "app"))
        from team_credit import make_learner
        return make_learner
    alpha = REFERENCES[name].alpha * alpha_scale
    return lambda spec, mode: make_reference(name, spec, mode, alpha=alpha)


def evaluation_entry(context: VerificationContext, case: Case, configs: list[tuple[str, float]],
                     log: list[dict[str, Any]], explicit: bool) -> dict[str, Any]:
    """Best reference results on one evaluation case."""
    inst = materialize(case.instance)
    probes, _, V = build_probes(inst, case.probe_seed)
    entry: dict[str, Any] = {"case_digest": case.digest(), "truth": probe_truth(probes),
                             "value_scale": float(np.max(np.abs(probes.truth.values), initial=0.0))}
    if case.group == "consistency" and not explicit:
        return entry  # absolute thresholds; no reference needed
    cap = context.scoring.error_cap
    best_area = {k: (math.inf, "") for k in KEYS}
    best_final = {k: (math.inf, "") for k in KEYS}
    best_fid = (math.inf, "")
    for name, scale in configs:
        start = time.time()
        try:
            run = run_evaluation_case(context, local_opener(factory(name, scale)), case)
        except (ValueError, MemoryError) as exc:  # a reference that refuses the instance
            log.append({"case": case.id, "learner": name, "alpha_scale": scale, "refused": str(exc)[:200]})
            continue
        label = f"{name}@{scale:g}"
        record = {"case": case.id, "learner": label, "ok": run.ok, "seconds": round(time.time() - start, 1),
                  "curve": run.curve, "fidelity": run.fidelity}
        log.append(record)
        print(json.dumps(record), flush=True)
        if not run.ok:
            continue
        for k in KEYS:
            area = curve_area([p[k] for p in run.curve], cap)
            if area < best_area[k][0]:
                best_area[k] = (area, label)
            final = run.curve[-1][k]
            if math.isfinite(final) and final < best_final[k][0]:
                best_final[k] = (final, label)
        if run.fidelity is not None and run.fidelity < best_fid[0]:
            best_fid = (min(run.fidelity, cap), label)
    entry["area"] = {k: min(v[0], cap) for k, v in best_area.items()}
    entry["final"] = {k: min(v[0], cap) for k, v in best_final.items()}
    entry["best"] = {**{f"area_{k}": v[1] for k, v in best_area.items()},
                     **{f"final_{k}": v[1] for k, v in best_final.items()}, "fidelity": best_fid[1]}
    if case.fidelity:
        entry["fidelity"] = min(best_fid[0], cap)
    del V
    return entry


def control_entry(context: VerificationContext, case: Case, configs: list[tuple[str, float]],
                  log: list[dict[str, Any]]) -> dict[str, Any]:
    """Best reference return, optimal return, and uniform return on one control case."""
    inst = materialize(case.instance)
    optimal = exact.start_value(inst.game, exact.optimal_values(inst.game))
    uniform = team_return(inst, uniform_policy(inst.game))
    best = (uniform, "uniform")
    for name, scale in configs:
        if name != "oracle" and name not in CONTROL_REFERENCES:
            continue
        start = time.time()
        run = run_control_case(context, local_opener(factory(name, scale)), case)
        label = f"{name}@{scale:g}"
        record = {"case": case.id, "learner": label, "ok": run.ok, "seconds": round(time.time() - start, 1),
                  "curve": run.curve, "optimal": optimal, "uniform": uniform, "error": run.error[:200]}
        log.append(record)
        print(json.dumps(record), flush=True)
        if run.ok and run.curve[-1]["return"] > best[0]:
            best = (run.curve[-1]["return"], label)
    return {"case_digest": case.digest(), "return": best[0], "best": best[1], "optimal": optimal,
            "uniform": uniform}


def main() -> int:
    """Calibrate and write the results."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ladder", type=Path, default=ROOT / "tests" / "private" / "ladder.json")
    parser.add_argument("--output", type=Path, default=ROOT / "tests" / "private" / "reference_results.json")
    parser.add_argument("--only", default="", help="comma-separated case ids or groups")
    parser.add_argument("--learner", default="", help="comma-separated learner names; default every reference")
    parser.add_argument("--alphas", default="1,0.25")
    parser.add_argument("--dry-run", action="store_true", help="print results without writing")
    parser.add_argument("--log", type=Path, default=ROOT / "experiment" / "calibration_log.jsonl")
    args = parser.parse_args()
    cases = load_cases(args.ladder)
    if args.only:
        keep = set(args.only.split(","))
        cases = tuple(c for c in cases if c.id in keep or c.group in keep)
    names = args.learner.split(",") if args.learner else list(REFERENCES)
    scales = [float(a) for a in args.alphas.split(",")] if "oracle" not in names else [1.0]
    configs = [(n, s) for n in names for s in scales]
    context = calibration_context(cases)
    results: dict[str, Any] = {}
    if args.output.is_file() and not args.dry_run:
        results = json.loads(args.output.read_text()).get("cases", {})
    log: list[dict[str, Any]] = []
    for case in cases:
        start = time.time()
        entry = (control_entry(context, case, configs, log) if case.group == "control"
                 else evaluation_entry(context, case, configs, log, bool(args.learner)))
        results[case.id] = entry
        summary = {k: entry.get(k) for k in ("area", "final", "fidelity", "return", "optimal", "best")}
        print(f"== {case.id} ({time.time() - start:.0f} s): {json.dumps(summary)}", flush=True)
        if not args.dry_run:
            args.output.write_text(json.dumps({"version": 1, "cases": results}, indent=1))
    args.log.parent.mkdir(parents=True, exist_ok=True)
    with args.log.open("a") as handle:
        for record in log:
            handle.write(json.dumps(record) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
