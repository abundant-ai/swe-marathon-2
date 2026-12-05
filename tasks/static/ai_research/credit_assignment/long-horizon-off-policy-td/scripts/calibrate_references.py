"""Tune every reference learner on every ladder case and store the best results.

Writes ``tests/private/reference_results.json``. For each case it records:

- ``best_area``: smallest mean (over the case's seeds) area under the
  excess-error curve among all reference configurations (evaluation);
- ``best_final`` and ``stable_final``: the best final excess error, and the
  best among runs that never diverged (stability cases);
- ``best_normalized``: the largest mean normalized final greedy return (control);
- which reference and configuration achieved each.

Each (case, configuration, seed) result is cached in a JSON-lines file so an
interrupted calibration resumes. Run locally; never shipped.

    uv run --frozen python ../scripts/calibrate_references.py --ladder ../tests/private/ladder.json \
        --out ../tests/private/reference_results.json --cache ../experiment/calibration.jsonl --jobs 4
"""

from __future__ import annotations

import argparse
import itertools
import json
import math
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "common"), str(ROOT / "tests")]

from credit_lab.references import reference  # noqa: E402
from credit_lab.runner import run  # noqa: E402

from verifier.ladder import load_ladder  # noqa: E402
from verifier.scoring import normalized_return  # noqa: E402

TRACE_GRID = {"alpha": (0.03, 0.1, 0.3), "lam": (0.9, 0.99)}
GRIDS = {
    "full": {
        "q_lambda": TRACE_GRID, "tree_backup": TRACE_GRID, "retrace": TRACE_GRID, "truncated_is": TRACE_GRID,
        "rbis": TRACE_GRID,
        "gq": {"alpha": (0.01, 0.05, 0.2), "lam": (0.5, 0.9)},
        "emphatic": {"alpha": (0.003, 0.01, 0.03), "lam": (0.5, 0.9)},
        "lstd": {"lam": (0.5, 0.9)},
        "target_network": {"lam": (0.9, 0.99)},
    },
    "small": {name: {} for name in ("q_lambda", "tree_backup", "retrace", "truncated_is", "rbis", "gq",
                                     "emphatic", "lstd", "target_network")},
}
LSTD_MAX_DIM = 4096


def configurations(grid: str) -> list[tuple[str, dict]]:
    """Every (reference, settings) pair in a grid. GQ ties β to α."""
    out = []
    for name, axes in GRIDS[grid].items():
        keys = sorted(axes)
        for values in itertools.product(*(axes[k] for k in keys)) if keys else [()]:
            settings = dict(zip(keys, values, strict=True))
            if name == "gq" and "alpha" in settings:
                settings["beta"] = settings["alpha"]
            out.append((name, settings))
    return out


def job(case_record: dict, name: str, settings: dict, seed: int) -> dict:
    """Run one reference configuration on one case and seed."""
    from verifier.ladder import build, case_from
    case = case_from(case_record)
    instance = build(case)
    start = time.perf_counter()
    result = run(instance, reference(name, **settings), case.mode, case.budget, seed)
    metric = result.metric
    final = float(np.mean(metric[-3:]))
    record = {"case": case.id, "name": name, "settings": settings, "seed": seed, "diverged": bool(result.diverged),
              "area": float(np.mean(metric)), "final": final, "seconds": time.perf_counter() - start}
    if case.mode == "control":
        optimal, uniform = result.reference_returns
        record["normalized"] = normalized_return(final, optimal, uniform) if not result.diverged else -math.inf
    return record


def key(record: dict) -> str:
    """Cache key of a (case, configuration, seed) result."""
    return json.dumps([record["case"], record["name"], record["settings"], record["seed"]], sort_keys=True)


def summarize(cases: list, records: list[dict]) -> dict:
    """Pick the best configuration per case."""
    out = {}
    for case in cases:
        mine = [r for r in records if r["case"] == case.id]
        groups: dict[str, list[dict]] = {}
        for r in mine:
            groups.setdefault(json.dumps([r["name"], r["settings"]], sort_keys=True), []).append(r)
        summary = {"configurations": len(groups)}
        rows = []
        for label, rs in groups.items():
            name, settings = json.loads(label)
            diverged = any(r["diverged"] for r in rs)
            rows.append({"name": name, "settings": settings, "diverged": diverged,
                         "area": float(np.mean([r["area"] for r in rs])),
                         "final": float(np.mean([r["final"] for r in rs])),
                         "normalized": float(np.mean([r.get("normalized", -math.inf) for r in rs]))})
        if case.mode == "evaluation":
            finite = [r for r in rows if math.isfinite(r["area"])]
            best = min(finite, key=lambda r: r["area"])
            stable = [r for r in rows if not r["diverged"] and math.isfinite(r["final"])]
            summary.update(best_area=best["area"], best_name=best["name"], best_settings=best["settings"],
                           best_final=min(r["final"] for r in finite),
                           stable_final=min(r["final"] for r in stable) if stable else math.inf)
        else:
            best = max(rows, key=lambda r: r["normalized"])
            summary.update(best_normalized=best["normalized"], best_name=best["name"], best_settings=best["settings"])
        summary["per_configuration"] = rows
        out[case.id] = summary
    return out


def main() -> int:
    """Run missing jobs in parallel, then write the summary."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ladder", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--grid", choices=tuple(GRIDS), default="full")
    parser.add_argument("--jobs", type=int, default=4)
    args = parser.parse_args()
    from verifier.ladder import build
    ladder = load_ladder(args.ladder)
    cases = [c for group in ("stability", "tabular", "accuracy", "control") for c in ladder[group]]
    done = {}
    if args.cache.exists():
        for line in args.cache.read_text().splitlines():
            record = json.loads(line)
            done[key(record)] = record
    todo = []
    for case in cases:
        dim = build(case).features.dim
        for name, settings in configurations(args.grid):
            if name == "lstd" and dim > LSTD_MAX_DIM:
                continue
            for seed in case.seeds:
                probe = {"case": case.id, "name": name, "settings": settings, "seed": seed}
                if key(probe) not in done:
                    todo.append((case.record(), name, settings, seed))
    print(f"{len(done)} cached, {len(todo)} to run", flush=True)
    args.cache.parent.mkdir(parents=True, exist_ok=True)
    with ProcessPoolExecutor(max_workers=args.jobs) as pool, args.cache.open("a") as cache:
        futures = [pool.submit(job, *t) for t in todo]
        for i, future in enumerate(as_completed(futures), 1):
            record = future.result()
            done[key(record)] = record
            cache.write(json.dumps(record) + "\n")
            cache.flush()
            if i % 20 == 0 or i == len(futures):
                print(f"{i}/{len(futures)} {record['case']} {record['name']} {record['seconds']:.1f}s", flush=True)
    summary = summarize(cases, list(done.values()))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps({"version": 1, "grid": args.grid, "cases": summary}, indent=1,
                                   default=lambda x: str(x)))
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
