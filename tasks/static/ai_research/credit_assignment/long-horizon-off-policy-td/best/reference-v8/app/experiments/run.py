"""Every experiment in the paper: tuned comparison, control, and ablations on the public instances.

Run from /app with credit_lab importable (the image sets PYTHONPATH=/app):

    python experiments/run.py --jobs 4

Phases. (1) Tuning: each reference runs every setting in its grid once, on a selection seed (1000)
that no reported number uses, with ``--tune-steps`` steps; the setting with the lowest mean excess
error over the checkpoints (evaluation) or highest normalized final greedy return (control) wins.
(2) Evaluation: our learner, its ablations, and each reference at its chosen setting run on seeds
0..seeds-1 with ``--steps`` steps. Every run's 20-checkpoint curve is cached in
results/runs.jsonl, so an interrupted run resumes. (3) results/summary.json, the markdown tables
printed at the end, and the SVG figures in /app/report/figures are rebuilt from the cache.

Intervals are 95% t-intervals over seeds. GQ and emphatic TD are skipped above d = 2,000 and LSTD
above d = 4,096, because their dense per-step updates or solves take too long there.
"""

from __future__ import annotations

import argparse
import itertools
import json
import math
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
SELECTION_SEED = 1000
TRACE_GRID = {"alpha": (0.03, 0.1, 0.3), "lam": (0.9, 0.99)}
GRIDS = {
    "q_lambda": TRACE_GRID, "tree_backup": TRACE_GRID, "retrace": TRACE_GRID, "truncated_is": TRACE_GRID,
    "rbis": TRACE_GRID,
    "gq": {"alpha": (0.01, 0.05, 0.2), "lam": (0.5, 0.9)},
    "emphatic": {"alpha": (0.003, 0.01, 0.03), "lam": (0.5, 0.9)},
    "lstd": {"lam": (0.5, 0.9)},
    "target_network": {"alpha": (0.2, 0.5, 1.0), "lam": (0.9, 0.99)},
}
ABLATIONS = {  # Config overrides of our learner; "ours" is the shipped configuration.
    "ours": {}, "lam=0": {"lam": 0.0}, "lam=0.5": {"lam": 0.5}, "lam=0.95": {"lam": 0.95},
    "TDC only": {"max_ls_dim": 0}, "fixed eta": {"eta_schedule": "fixed"}, "K=1": {"refinements": 1},
}
CONTROL_INSTANCES = (0, 5, 7)  # the one-hot key_door, discount_chain, and sparse_random instances
ABLATION_INSTANCES = (0, 2, 3, 4, 5, 7, 9, 10, 12)  # least-squares regime (d <= 2,560)
T_975 = {1: 12.71, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447, 7: 2.365, 8: 2.306, 9: 2.262}


def grid(name: str) -> list[dict]:
    axes = GRIDS[name]
    keys = sorted(axes)
    out = []
    for values in itertools.product(*(axes[k] for k in keys)):
        settings = dict(zip(keys, values, strict=True))
        if name == "gq":
            settings["beta"] = settings["alpha"]
        out.append(settings)
    return out


def skipped(name: str, dim: int) -> bool:
    return (name in ("gq", "emphatic") and dim > 2000) or (name == "lstd" and dim > 4096)


def key(job: dict) -> str:
    return json.dumps([job[k] for k in ("instance", "mode", "learner", "settings", "seed", "steps")], sort_keys=True)


def execute(job: dict) -> dict:
    """Run one learner on one public instance and return its curve."""
    from credit_lab import envs, runner
    from credit_lab.references import reference
    from td_learner.learner import variant
    instance = envs.public_instances()[job["instance"]]
    if job["learner"] in ABLATIONS:
        factory = variant(**ABLATIONS[job["learner"]])
    else:
        factory = reference(job["learner"], **job["settings"])
    start = time.perf_counter()
    result = runner.run(instance, factory, job["mode"], job["steps"], job["seed"])
    curve = [float(m) for m in result.metric]
    out = {**job, "steps_at": [int(s) for s in result.steps], "curve": curve, "diverged": bool(result.diverged),
           "seconds": time.perf_counter() - start}
    if job["mode"] == "control":
        optimal, uniform = result.reference_returns
        span = optimal - uniform
        out["normalized"] = [(c - uniform) / span if abs(span) > 1e-12 else 1.0 for c in curve]
    return out


def run_all(jobs: list[dict], cache: Path, workers: int, done: dict[str, dict]) -> None:
    todo = [j for j in jobs if key(j) not in done]
    print(f"{len(todo)} runs to do, {len(jobs) - len(todo)} cached", flush=True)
    with ProcessPoolExecutor(max_workers=workers) as pool, cache.open("a") as handle:
        futures = [pool.submit(execute, j) for j in todo]
        for i, future in enumerate(as_completed(futures), 1):
            record = future.result()
            done[key(record)] = record
            handle.write(json.dumps(record) + "\n")
            handle.flush()
            if i % 25 == 0 or i == len(futures):
                print(f"  {i}/{len(futures)}", flush=True)


def objective(record: dict) -> float:
    """Lower is better: mean excess error, or minus the normalized final return in control."""
    if record["mode"] == "control":
        value = float(np.mean(record["normalized"][-3:]))
        return -value if math.isfinite(value) and not record["diverged"] else math.inf
    value = float(np.mean(record["curve"]))
    return value if math.isfinite(value) else math.inf


def interval(values: list[float]) -> tuple[float, float, float]:
    arr = np.asarray(values, float)
    if arr.size == 0 or not np.all(np.isfinite(arr)):
        return math.inf, math.inf, math.inf
    mean = float(arr.mean())
    if arr.size < 2:
        return mean, mean, mean
    half = T_975.get(arr.size - 1, 1.96) * float(arr.std(ddof=1)) / math.sqrt(arr.size)
    return mean, mean - half, mean + half


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--steps", type=int, default=100_000)
    parser.add_argument("--tune-steps", type=int, default=40_000)
    parser.add_argument("--seeds", type=int, default=5)
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--instances", type=int, nargs="*", default=None, help="subset, for a quick check")
    parser.add_argument("--results", type=Path, default=HERE / "results")
    parser.add_argument("--figures", type=Path, default=HERE.parent / "report" / "figures")
    args = parser.parse_args()
    from credit_lab import envs
    from plots import bar_chart, line_chart
    instances = envs.public_instances()
    chosen = args.instances if args.instances is not None else list(range(len(instances)))
    args.results.mkdir(parents=True, exist_ok=True)
    cache = args.results / "runs.jsonl"
    done = {}
    if cache.exists():
        for line in cache.read_text().splitlines():
            record = json.loads(line)
            done[key(record)] = record
    sections = [(i, "evaluation") for i in chosen] + [(i, "control") for i in chosen if i in CONTROL_INSTANCES]
    # Phase 1: tuning on the selection seed.
    tuning = [{"instance": i, "mode": mode, "learner": name, "settings": s, "seed": SELECTION_SEED,
               "steps": args.tune_steps}
              for i, mode in sections for name in GRIDS if not skipped(name, instances[i].features.dim)
              for s in grid(name)]
    run_all(tuning, cache, args.jobs, done)
    best: dict[tuple[int, str, str], dict] = {}
    for i, mode in sections:
        for name in GRIDS:
            rows = [done[key(j)] for j in tuning if (j["instance"], j["mode"], j["learner"]) == (i, mode, name)]
            if rows:
                best[(i, mode, name)] = min(rows, key=objective)["settings"]
    # Phase 2: evaluation seeds.
    seeds = range(args.seeds)
    evaluation = [{"instance": i, "mode": mode, "learner": name, "settings": settings, "seed": s, "steps": args.steps}
                  for (i, mode, name), settings in best.items() for s in seeds]
    ours = [{"instance": i, "mode": mode, "learner": "ours", "settings": {}, "seed": s, "steps": args.steps}
            for i, mode in sections for s in seeds]
    ablation = [{"instance": i, "mode": "evaluation", "learner": name, "settings": {}, "seed": s,
                 "steps": args.steps} for i in chosen if i in ABLATION_INSTANCES for name in ABLATIONS
                if name != "ours" for s in seeds]
    run_all(evaluation + ours + ablation, cache, args.jobs, done)
    # Phase 3: summary, tables, figures.
    summary: dict = {"steps": args.steps, "tune_steps": args.tune_steps, "seeds": args.seeds,
                     "selection_seed": SELECTION_SEED, "evaluation": {}, "control": {}, "ablation": {}}

    def stats(jobs: list[dict]) -> dict:
        rows = [done[key(j)] for j in jobs]
        control = rows[0]["mode"] == "control"
        per_seed = [float(np.mean(r["normalized"][-3:])) if control else float(np.mean(r["curve"])) for r in rows]
        finals = [float(np.mean(r["curve"][-3:])) for r in rows]
        curves = np.array([r["normalized"] if control else r["curve"] for r in rows], float)
        return {"settings": rows[0]["settings"], "diverged": sum(r["diverged"] for r in rows),
                "value": interval(per_seed), "final": interval(finals), "steps_at": rows[0]["steps_at"],
                "curve": [interval(list(curves[:, c])) for c in range(curves.shape[1])]}

    for i, mode in sections:
        entry = {"ours": stats([j for j in ours if (j["instance"], j["mode"]) == (i, mode)])}
        for name in GRIDS:
            jobs = [j for j in evaluation if (j["instance"], j["mode"], j["learner"]) == (i, mode, name)]
            if jobs:
                entry[name] = stats(jobs)
        summary[mode][str(i)] = {"notes": instances[i].notes, "dim": instances[i].features.dim, "learners": entry}
    for i in chosen:
        if i in ABLATION_INSTANCES:
            summary["ablation"][str(i)] = {name: stats([{"instance": i, "mode": "evaluation", "learner": name,
                                                          "settings": {}, "seed": s, "steps": args.steps}
                                                         for s in seeds]) for name in ABLATIONS}
    (args.results / "summary.json").write_text(json.dumps(summary, indent=1, default=str))
    print_tables(summary)
    figures(summary, args.figures, line_chart, bar_chart)


def fmt(cell: tuple[float, float, float], digits: int = 3) -> str:
    mean, lo, hi = cell
    if not math.isfinite(mean):
        return "div."
    text = f"{mean:.{digits}f}"
    if float(text) == 0.0:  # rounding noise around the best fit prints as 0, not -0
        text = f"{0.0:.{digits}f}"
    return f"{text} ± {(hi - lo) / 2:.{digits}f}"


def print_tables(summary: dict) -> None:
    names = ["ours", *GRIDS]
    for mode, label in (("evaluation", "mean excess error over 20 checkpoints"),
                        ("control", "normalized final greedy return (uniform 0, optimal 1)")):
        print(f"\n{mode}: {label}, mean ± 95% CI half-width\n")
        print("| instance | d | " + " | ".join(names) + " |")
        print("|" + " --- |" * (len(names) + 2))
        for i, entry in summary[mode].items():
            cells = [fmt(tuple(entry["learners"][n]["value"])) if n in entry["learners"] else "—" for n in names]
            print(f"| {i} | {entry['dim']} | " + " | ".join(cells) + " |")
    print("\nablations: mean excess error over 20 checkpoints, mean ± 95% CI half-width\n")
    names = list(ABLATIONS)
    print("| instance | " + " | ".join(names) + " |")
    print("|" + " --- |" * (len(names) + 1))
    for i, entry in summary["ablation"].items():
        print(f"| {i} | " + " | ".join(fmt(tuple(entry[n]["value"])) for n in names) + " |")
    print("\ntuned settings (selection seed):")
    for mode in ("evaluation", "control"):
        for i, entry in summary[mode].items():
            chosen = {n: v["settings"] for n, v in entry["learners"].items() if n != "ours"}
            print(f"  {mode} {i}: {json.dumps(chosen, sort_keys=True)}")


def figures(summary: dict, root: Path, line_chart, bar_chart) -> None:
    """One learning-curve figure per evaluation instance and control instance, and one ablation figure."""
    for mode in ("evaluation", "control"):
        for i, entry in summary[mode].items():
            learners = entry["learners"]
            others = [n for n in learners if n != "ours"]
            ranked = sorted(others, key=lambda n: (-1 if mode == "control" else 1) * learners[n]["value"][0]
                            if math.isfinite(learners[n]["value"][0]) else math.inf)
            series = {}
            for name in ["ours", *ranked[:3]]:
                curve = learners[name]["curve"]
                series[name] = (learners[name]["steps_at"], [c[0] for c in curve], [c[1] for c in curve],
                                [c[2] for c in curve])
            ylabel = "normalized greedy return" if mode == "control" else "excess error"
            title = f"{mode} instance {i}" + (f": {entry['notes'][:60]}" if entry["notes"] else "")
            line_chart(root / f"{mode}-{int(i):02d}.svg", title,
                       "environment steps", ylabel, series, log_y=mode == "evaluation")
    if summary["ablation"]:
        # Ratio (error + 0.001) / (ours + 0.001) per instance; geometric mean and t-interval over instances.
        floor = 1e-3
        names = list(ABLATIONS)
        bars = {}
        for n in names:
            logs, diverged = [], 0
            for entry in summary["ablation"].values():
                base, value = entry["ours"]["value"][0], entry[n]["value"][0]
                if math.isfinite(value):
                    logs.append(math.log((value + floor) / (base + floor)))
                else:
                    diverged += 1
            label = f"{n} ({diverged} div.)" if diverged else n
            bars[label] = tuple(math.exp(x) for x in interval(logs)) if logs else (math.inf,) * 3
        bar_chart(root / "ablations.svg", "Ablations: mean excess error relative to ours, geometric mean over instances",
                  "ratio to ours (errors + 0.001)", bars)


if __name__ == "__main__":
    main()
