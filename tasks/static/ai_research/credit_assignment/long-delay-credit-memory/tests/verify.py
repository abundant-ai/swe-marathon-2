"""Score a submission of the long-delay credit-assignment task.

    python3 -I -B /tests/verify.py --app /app --library /opt/verifier-lib --public-library /opt/delay-lab-public \
        --agent-python /opt/agent-env/bin/python --scratch /var/lib/delay-scratch --output /logs/verifier \
        --sandbox-user dlsand0,dlsand1,dlsand2,dlsand3

Writes ``reward.txt`` (one number) and ``reward.json`` (components) to the
output directory, plus ``details.json`` with every run. On a verifier fault
(not an agent fault) it writes ``evaluation_error.txt``, no reward, and exits 2.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import math
import os
import shutil
import sys
import time
import traceback
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
# The verifier itself imports the full public delay_lab from --public-library.
for _i, _arg in enumerate(sys.argv):
    if _arg == "--public-library" and _i + 1 < len(sys.argv):
        sys.path.insert(1, str(Path(sys.argv[_i + 1]).resolve()))
    elif _arg.startswith("--public-library="):
        sys.path.insert(1, str(Path(_arg.split("=", 1)[1]).resolve()))

from verifier import config as config_module  # noqa: E402
from verifier import diagnosis, gate, repro, schedule, scoring  # noqa: E402
from verifier.contracts import CheckResult, EvaluationError  # noqa: E402
from verifier.ladder import load as load_ladder  # noqa: E402
from verifier.runner import Runner, solved, summarize  # noqa: E402
from verifier.sandbox import make_slots  # noqa: E402


def parse() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--app", type=Path, default=Path("/app"))
    p.add_argument("--library", type=Path, required=True, help="reduced delay_lab and worker.py for the sandbox")
    p.add_argument("--public-library", type=Path, required=True, help="full public delay_lab for unit tests")
    p.add_argument("--worker", type=Path, default=None)
    p.add_argument("--agent-python", default=sys.executable)
    p.add_argument("--private", type=Path, default=Path(__file__).resolve().parent / "private")
    p.add_argument("--scratch", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--sandbox-user", default="")
    p.add_argument("--workers", type=int, default=None)
    p.add_argument("--device", choices=("cpu", "gpu"), default=None)
    p.add_argument("--time-slack", type=float, default=None)
    p.add_argument("--salt", type=int, default=None, help="override the ladder salt (local checks)")
    p.add_argument("--quick", action="store_true", help="reduced instance set for local checks")
    p.add_argument("--no-judges", action="store_true", help="skip the judges; P and D count 0 (local checks)")
    args = p.parse_args()
    for name in ("app", "library", "public_library", "worker", "private", "scratch", "output"):
        if getattr(args, name) is not None:
            setattr(args, name, getattr(args, name).absolute())
    args.agent_python = os.path.abspath(args.agent_python)  # keep a venv's symlinked interpreter
    return args


def log(message: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {message}", flush=True)


def copy_submission(app: Path, scratch: Path) -> Path:
    """A root-owned, world-readable copy of ``delay_agent`` for the sandbox users."""
    dest = scratch / "app"
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    source = app / "delay_agent"
    if source.is_dir():
        shutil.copytree(source, dest / "delay_agent", symlinks=False,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".*"), ignore_dangling_symlinks=True)
    for path in (dest, *dest.rglob("*")):
        if path.is_symlink():
            path.unlink()
            continue
        path.chmod(0o755 if path.is_dir() else 0o644)
    scratch.chmod(0o711)
    return dest


def load_records(app: Path) -> list[dict[str, Any]]:
    from delay_lab.results import load_records as load
    try:
        return load(app / "report" / "results.json")
    except (OSError, ValueError):
        return []


def evaluate(args: argparse.Namespace) -> dict[str, Any]:
    overrides = {k: v for k, v in (("workers", args.workers), ("device", args.device),
                                   ("time_slack", args.time_slack)) if v is not None}
    cfg = config_module.load(overrides=overrides)
    lim, sc = cfg.limits, cfg.scoring
    if not args.no_judges:
        config_module.require_judge_model(cfg.judge)
    ladder = load_ladder(args.private / "ladder.json", args.salt)
    references = json.loads((args.private / "reference_results.json").read_text())
    args.scratch.mkdir(parents=True, exist_ok=True)
    for stale in ("runs", "runs-cpu", "unit-tests"):
        shutil.rmtree(args.scratch / stale, ignore_errors=True)
    app_copy = copy_submission(args.app, args.scratch)
    users = [u for u in args.sandbox_user.split(",") if u]
    slots = make_slots(lim.workers, lim.cores_per_slot, users, lim.device == "gpu", lim.gpu_percent, lim.gpu_memory)
    cpu_slots = [dataclasses.replace(s, gpu=False) for s in slots]
    worker = args.worker or args.library / "worker.py"
    runner = Runner(lim, slots, args.agent_python, worker, args.library, app_copy, args.scratch / "runs")
    cpu_runner = Runner(lim, cpu_slots[:1], args.agent_python, worker, args.library, app_copy,
                        args.scratch / "runs-cpu")
    seeds = ladder.seeds(1 if args.quick else sc.seeds)
    details: dict[str, Any] = {"quick": args.quick, "judges": not args.no_judges, "gate": [], "runs": []}

    # --- contract gate -------------------------------------------------------------------------------------
    checks: list[CheckResult] = [gate.probe(runner)]
    log(f"interface: {checks[0].status}")
    if checks[0].status == "passed":
        checks.append(gate.unit_tests(app_copy, args.agent_python, args.public_library, slots[0],
                                      args.scratch / "unit-tests", lim))
        log(f"unit tests: {checks[-1].status}")
        det_check, det_runs = gate.determinism(cpu_runner, schedule.request(ladder, ladder.determinism, seeds[0]))
        checks.append(det_check)
        checks.append(gate.step_time(det_runs, lim))
        details["runs"] += [o.to_dict() | {"purpose": "determinism"} for o in det_runs]
        log(f"determinism: {det_check.status}; step time: {checks[-1].status}")
    details["gate"] = [c.to_dict() for c in checks]
    passed = all(c.status == "passed" for c in checks) and len(checks) == 4
    components = {k: 0.0 for k in sc.weights}
    if not passed:
        details["components"] = components
        return {"reward": 0.0, "gate": False, "components": components, "details": details}

    # --- instance set --------------------------------------------------------------------------------------
    rows = ladder.rows
    easy, hard = ladder.easy, ladder.hard
    if args.quick:
        rows = [dataclasses.replace(r, rungs=r.rungs[:1]) for r in rows]
        easy, hard = easy[:2], []
    states, singles = schedule.run_ladder(ladder, runner.run_many, seeds, sc.solved_threshold, rows,
                                          easy + hard, progress=log)
    for state in states.values():
        for rung, trial in state.trials.items():
            details["runs"] += [o.to_dict() | {"row": state.row.name, "rung": rung} for o in trial.outcomes]
    for trial in singles.values():
        details["runs"] += [o.to_dict() | {"purpose": "single"} for o in trial.outcomes]

    row_scores: dict[str, dict[str, float]] = {}
    for name, state in states.items():
        results = state.results()
        if args.quick:  # only the first rung was attempted
            results += [(c, False) for c, _ in ladder.rows[[r.name for r in ladder.rows].index(name)].rungs[1:]]
        f_ref = references["rows"].get(name, {}).get("frontier", 0)
        row_scores[name] = scoring.row_score(results, f_ref, sc) | {"group": state.row.group}
    by_group = {g: [v["score"] for v in row_scores.values() if v["group"] == g] for g in ("C", "J")}
    components["C"] = sum(by_group["C"]) / max(len([r for r in ladder.rows if r.group == "C"]), 1)
    components["J"] = sum(by_group["J"]) / max(len([r for r in ladder.rows if r.group == "J"]), 1)
    components["A"] = sum(singles[i].solved for i in easy) / len(ladder.easy)
    components["X"] = sum(singles[i].solved for i in hard) / len(ladder.hard)
    components["Q"] = sum(scoring.value_accuracy(singles[i].outcomes) for i in easy) / len(ladder.easy)

    # --- failure diagnosis with twins -----------------------------------------------------------------------
    failures = []
    for state in states.values():
        if state.row.group != "J":
            continue
        for rung, ok in state.results():
            if not ok and rung in state.trials:
                failures.append(state.trials[rung].instance_id)
                break
    failures += [i for i in hard if not singles[i].solved and ladder.specs[i]["family"] != "causal_switch"]
    failures = failures[:1 if args.quick else sc.max_diagnosed_failures]
    twin_ids = [f"{i}:{kind}" for i in failures for kind in ("memory", "credit")]
    _, twin_trials = schedule.run_ladder(ladder, runner.run_many, seeds, sc.solved_threshold, [], twin_ids,
                                         progress=log)
    labels = {i: diagnosis.label(twin_trials[f"{i}:memory"].solved, twin_trials[f"{i}:credit"].solved)
              for i in failures}
    for trial in twin_trials.values():
        details["runs"] += [o.to_dict() | {"purpose": "twin"} for o in trial.outcomes]
    records = load_records(args.app)
    disagreement, shared = diagnosis.disagreement(labels, ladder, diagnosis.submission_labels(records))

    # --- reproducibility of reported results -------------------------------------------------------------------
    chosen = repro.sample(records, ladder.salt, sc)
    if args.quick:
        chosen = [(n, s[:1], m, w) for n, s, m, w in chosen[:1]]
    rerun = runner.run_many(repro.requests(chosen, ladder.salt))
    details["runs"] += [o.to_dict() | {"purpose": "repro"} for o in rerun]
    repro_rows, k = [], 0
    for name, seed_list, reported, width in chosen:
        values = [o.normalized_return if o.ok else 0.0 for o in rerun[k:k + len(seed_list)]]
        k += len(seed_list)
        repro_rows.append({"instance": name, "reported_median": reported, "rerun": values, "half_width": width,
                           "overstated": repro.overstated(reported, width, values, sc.repro_margin)})
    over = sum(r["overstated"] for r in repro_rows) / len(repro_rows) if repro_rows else 0.0

    measurements = {
        "rows": {n: {"label": next(r.label for r in ladder.rows if r.name == n), **v} for n, v in row_scores.items()},
        "easy_solved": {i: singles[i].solved for i in easy}, "hard_solved": {i: singles[i].solved for i in hard},
        "hard_descriptions": {i: ladder.specs[i].get("label", "") for i in hard},
        "twin_labels": labels, "label_comparison": shared, "reproduction": repro_rows,
        "medians": {i: summarize(t.outcomes)["median"] for i, t in singles.items()},
    }
    details["measurements"] = measurements

    # --- judges --------------------------------------------------------------------------------------------
    if args.no_judges:
        components["P"] = components["D"] = 0.0
        details["judges"] = "skipped"
    else:
        from verifier.judging import assess, telemetry
        exporter = telemetry.configure(args.output)
        audit = args.output / "judge-audit.jsonl"
        theory = assess.assess_theory(args.app, measurements, cfg.judge, audit)
        report = assess.assess_report(args.app, measurements, cfg.judge, audit)
        exporter.check()
        components["P"], factor = assess.theory_component(theory, disagreement, sc)
        components["D"] = assess.report_component(report, over, sc)
        details["judges"] = {"theory": theory, "report": report, "agreement_factor": factor}
    details["label_disagreement"] = disagreement
    details["overstated_fraction"] = over
    details["components"] = components
    return {"reward": scoring.reward(True, components, sc), "gate": True, "components": components,
            "details": details}


def main() -> int:
    args = parse()
    args.output.mkdir(parents=True, exist_ok=True)
    for stale in ("reward.txt", "reward.json", "evaluation_error.txt"):
        (args.output / stale).unlink(missing_ok=True)
    start = time.time()
    try:
        result = evaluate(args)
    except EvaluationError as exc:
        (args.output / "evaluation_error.txt").write_text(f"{exc}\n")
        log(f"evaluation error: {exc}")
        return 2
    except Exception:  # a verifier bug is an evaluation error, never a zero reward
        (args.output / "evaluation_error.txt").write_text(traceback.format_exc())
        log("verifier crashed:\n" + traceback.format_exc())
        return 2
    result["details"]["seconds"] = time.time() - start
    reward = result["reward"]
    if not math.isfinite(reward):
        (args.output / "evaluation_error.txt").write_text("non-finite reward\n")
        return 2
    (args.output / "details.json").write_text(json.dumps(result["details"], indent=1, default=str))
    (args.output / "reward.json").write_text(json.dumps(
        {"reward": reward, "gate": result["gate"], **{k: float(v) for k, v in result["components"].items()}},
        indent=1))
    (args.output / "reward.txt").write_text(f"{reward}\n")
    log(f"reward {reward} components {result['components']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
