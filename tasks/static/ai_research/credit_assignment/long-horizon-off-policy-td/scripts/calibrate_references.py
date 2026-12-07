"""Tune every reference learner on every scored ladder case and store held-out results.

Writes ``tests/private/reference_results.json``. Tuning uses a selection seed
that the verifier never uses; the chosen configurations are then rerun on the
case's own seeds, and only those runs set the comparators:

1. Every configuration in the grid runs once on the case's selection seed.
2. Configurations are ranked on that run: by area under the excess-error
   curve (accuracy), by the tail statistic among non-divergent runs
   (stability), or by normalized final greedy return (control).
3. The top ``FINALISTS`` run on the case's seeds. The first in selection
   order whose runs are all finite sets the comparator.

For each case the file records the comparator (``best_area``,
``stable_tail``, or ``best_normalized``), the chosen reference and settings,
the selection rule, and every configuration's selection result with its curve.
The tail statistic of a run is the largest excess error over its last
``TAIL`` checkpoints.

Each (case, configuration, seed) result is cached in a JSON-lines file so an
interrupted calibration resumes. Run locally; never shipped.

    uv run --frozen python ../scripts/calibrate_references.py --ladder ../tests/private/ladder.json \
        --out ../tests/private/reference_results.json --cache ../experiment/calibration.jsonl --jobs 4
"""

from __future__ import annotations

import os

# One BLAS thread per job, as in the verifier's workers. Without this each job starts a thread per
# core, and on a busy machine the spinning threads multiply the run time many times over.
for _name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS",
              "VECLIB_MAXIMUM_THREADS"):
    os.environ.setdefault(_name, "1")

import argparse
import hashlib
import itertools
import json
import math
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from functools import lru_cache
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "common"), str(ROOT / "tests")]

from credit_lab.references import reference  # noqa: E402
from credit_lab.runner import run  # noqa: E402

from verifier.ladder import load_ladder, salted_seed  # noqa: E402
from verifier.scoring import TAIL_CHECKPOINTS, normalized_return, tail_error  # noqa: E402

TRACE_GRID = {"alpha": (0.03, 0.1, 0.3), "lam": (0.9, 0.99)}
GRIDS = {
    "tuned": {
        "q_lambda": TRACE_GRID, "tree_backup": TRACE_GRID, "retrace": TRACE_GRID, "truncated_is": TRACE_GRID,
        "rbis": TRACE_GRID,
        "gq": {"alpha": (0.01, 0.05, 0.2), "lam": (0.5, 0.9)},
        "emphatic": {"alpha": (0.003, 0.01, 0.03), "lam": (0.5, 0.9)},
        "lstd": {"lam": (0.5, 0.9)},
        "target_network": {"alpha": (0.2, 0.5, 1.0), "lam": (0.9, 0.99)},
    },
    "defaults": {name: {} for name in ("q_lambda", "tree_backup", "retrace", "truncated_is", "rbis", "gq",
                                        "emphatic", "lstd", "target_network")},
}
LSTD_MAX_DIM = 4096
FINALISTS = 3
# Author-only salt for selection seeds; the verifier never draws these.
SELECTION_SALT = 0x5E1EC7


def configurations(grid: str) -> list[tuple[str, dict]]:
    """Every (reference, settings) pair in a grid. GQ ties beta to alpha."""
    out = []
    for name, axes in GRIDS[grid].items():
        keys = sorted(axes)
        for values in itertools.product(*(axes[k] for k in keys)) if keys else [()]:
            settings = dict(zip(keys, values, strict=True))
            if name == "gq" and "alpha" in settings:
                settings["beta"] = settings["alpha"]
            out.append((name, settings))
    return out


def selection_seed(case_id: str) -> int:
    """The seed a case's tuning runs use. It is never one of the case's own seeds."""
    return salted_seed(SELECTION_SALT, f"selection:{case_id}")


def job(case_record: dict, name: str, settings: dict, seed: int) -> dict:
    """Run one reference configuration on one case and seed."""
    from verifier.ladder import build, case_from
    case = case_from(case_record)
    instance = build(case)
    start = time.perf_counter()
    result = run(instance, reference(name, **settings), case.mode, case.budget, seed)
    metric = result.metric
    record = {"case": case.id, "name": name, "settings": settings, "seed": seed, "diverged": bool(result.diverged),
              "area": float(np.mean(metric)), "final": float(metric[-1]),
              "tail": tail_error(metric), "curve": [float(m) for m in metric],
              "seconds": time.perf_counter() - start}
    if case.mode == "control":
        record["returns"] = list(result.reference_returns)
    return record


@lru_cache(maxsize=None)
def control_returns(case_json: str) -> tuple[float, float]:
    """``(optimal, uniform)`` returns of a control case, for records cached without them."""
    from credit_lab import exact
    from verifier.ladder import build, case_from
    instance = build(case_from(json.loads(case_json)))
    S, A = instance.mdp.num_states, instance.mdp.num_actions
    return (exact.policy_return(instance.mdp, exact.greedy(exact.q_star(instance.mdp, instance.gamma)), instance.gamma),
            exact.policy_return(instance.mdp, np.full((S, A), 1.0 / A), instance.gamma))


def refresh(cases: list, done: dict[str, dict]) -> None:
    """Score control records on the final checkpoint's greedy return, normalized (uniform 0, optimal 1)."""
    by_id = {c.id: c for c in cases if c.group == "control"}
    for record in done.values():
        case = by_id.get(record["case"])
        if case is None:
            continue
        optimal, uniform = record.get("returns") or control_returns(json.dumps(case.record(), sort_keys=True))
        final = record["curve"][-1]
        record["normalized"] = (normalized_return(final, optimal, uniform)
                                if not record["diverged"] and math.isfinite(final) else -math.inf)


# Digest of each case's full record, by id, so that a cached run is reused only for the same case
# parameters: a case whose params changed under the same id (a new relabel seed, say) runs again.
_CASE_DIGESTS: dict[str, str] = {}


def key(record: dict) -> str:
    """Cache key of a (case parameters, configuration, seed) result."""
    return json.dumps([record["case"], _CASE_DIGESTS.get(record["case"]), record["name"], record["settings"],
                       record["seed"]], sort_keys=True)


def criterion(case) -> str:
    """What a case's comparator measures."""
    return {"stability": "tail", "tabular": "area", "accuracy": "area", "control": "normalized"}[case.group]


def ranked(case, rows: list[dict]) -> list[dict]:
    """Selection-seed results, best first, under the case's criterion.

    Ties break by configuration name and settings, so planning and summarizing, which see the
    rows in different orders, pick the same finalists.
    """
    def tie(r: dict) -> tuple:
        return (r["name"], json.dumps(r["settings"], sort_keys=True))
    if case.group == "control":
        return sorted(rows, key=lambda r: (-r["normalized"], tie(r)))
    if case.group == "stability":
        rows = [r for r in rows if not r["diverged"] and math.isfinite(r["tail"])]
        return sorted(rows, key=lambda r: (r["tail"], tie(r)))
    return sorted([r for r in rows if not r["diverged"] and math.isfinite(r["area"])],
                  key=lambda r: (r["area"], tie(r)))


def scored_value(case, runs: list[dict]) -> float:
    """The criterion over the case's seeds: the worst seed's tail for stability, else the mean.

    Non-finite if any evaluation run diverged.
    """
    if any(r["diverged"] for r in runs) and case.group != "control":
        return math.inf
    values = [r[criterion(case)] for r in runs]
    if not all(math.isfinite(v) for v in values):
        return -math.inf if case.group == "control" else math.inf
    return float(np.max(values)) if case.group == "stability" else float(np.mean(values))


def stable_curve(curves: list[list[float]]) -> list[float]:
    """Pointwise worst seed over the last ``TAIL_CHECKPOINTS`` checkpoints."""
    return [float(v) for v in np.max([c[-TAIL_CHECKPOINTS:] for c in curves], axis=0)]


def summarize(cases: list, done: dict[str, dict]) -> dict:
    """Pick each case's comparator from held-out runs of its finalists."""
    out = {}
    for case in cases:
        sel = selection_seed(case.id)
        rows = [r for r in done.values() if r["case"] == case.id and r["seed"] == sel]
        order = ranked(case, rows)
        chosen, finalists = None, []
        for row in order[:FINALISTS]:
            runs = [done.get(key({"case": case.id, "name": row["name"], "settings": row["settings"], "seed": s}))
                    for s in case.seeds]
            if any(r is None for r in runs):
                raise SystemExit(f"missing held-out runs for {case.id}")
            value = scored_value(case, runs)
            finalists.append({"name": row["name"], "settings": row["settings"], "value": value,
                              "curves": [r["curve"] for r in runs]})
            if chosen is None and math.isfinite(value):
                chosen = finalists[-1]
        if chosen is None:
            raise SystemExit(f"no finite comparator for {case.id}")
        field = {"stability": "stable_tail", "tabular": "best_area", "accuracy": "best_area",
                 "control": "best_normalized"}[case.group]
        extra = {"stable_curve": stable_curve(chosen["curves"])} if case.group == "stability" else {}
        out[case.id] = {field: chosen["value"], **extra, "case_digest": _CASE_DIGESTS.get(case.id),
                        "best_name": chosen["name"],
                        "best_settings": chosen["settings"],
                        "selection": {"seed": sel, "criterion": criterion(case), "finalists": finalists,
                                      "configurations": [{k: r.get(k) for k in ("name", "settings", "diverged",
                                                          "area", "tail", "normalized", "curve")} for r in rows]}}
    return out


def plan(cases: list, grid: str, done: dict[str, dict]) -> tuple[list[tuple], list[tuple]]:
    """Missing selection runs, and missing held-out runs of finalists already known."""
    from verifier.ladder import build
    configs = configurations(grid)
    selection, held_out = [], []
    for case in cases:
        dim = build(case).features.dim
        sel = selection_seed(case.id)
        assert sel not in case.seeds
        rows = []
        for name, settings in configs:
            if name == "lstd" and dim > LSTD_MAX_DIM:
                continue
            probe = {"case": case.id, "name": name, "settings": settings, "seed": sel}
            if key(probe) in done:
                rows.append(done[key(probe)])
            else:
                selection.append((case.record(), name, settings, sel))
        if len(rows) == sum(1 for n, _ in configs if not (n == "lstd" and dim > LSTD_MAX_DIM)):
            for row in ranked(case, rows)[:FINALISTS]:
                for seed in case.seeds:
                    probe = {"case": case.id, "name": row["name"], "settings": row["settings"], "seed": seed}
                    if key(probe) not in done:
                        held_out.append((case.record(), row["name"], row["settings"], seed))
    return selection, held_out


def execute(todo: list[tuple], done: dict[str, dict], cache: Path, jobs: int, label: str) -> None:
    """Run jobs in parallel, appending each result to the cache."""
    print(f"{label}: {len(todo)} to run", flush=True)
    with ProcessPoolExecutor(max_workers=jobs) as pool, cache.open("a") as handle:
        futures = [pool.submit(job, *t) for t in todo]
        for i, future in enumerate(as_completed(futures), 1):
            record = future.result()
            done[key(record)] = record
            handle.write(json.dumps(record) + "\n")
            handle.flush()
            if i % 20 == 0 or i == len(futures):
                print(f"{label} {i}/{len(futures)} {record['case']} {record['name']} {record['seconds']:.1f}s",
                      flush=True)


def main() -> int:
    """Run missing selection runs, then held-out finalist runs, then write the summary."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ladder", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--grid", choices=tuple(GRIDS), default="tuned")
    parser.add_argument("--jobs", type=int, default=4)
    args = parser.parse_args()
    ladder = load_ladder(args.ladder)
    cases = [c for group in ("stability", "tabular", "accuracy", "control") for c in ladder[group]]
    for case in cases:
        _CASE_DIGESTS[case.id] = hashlib.sha256(json.dumps(case.record(), sort_keys=True).encode()).hexdigest()
    done: dict[str, dict] = {}
    if args.cache.exists():
        for line in args.cache.read_text().splitlines():
            record = json.loads(line)
            done[key(record)] = record
    args.cache.parent.mkdir(parents=True, exist_ok=True)
    print(f"{len(done)} cached", flush=True)
    refresh(cases, done)
    selection, _ = plan(cases, args.grid, done)
    execute(selection, done, args.cache, args.jobs, "selection")
    refresh(cases, done)
    _, held_out = plan(cases, args.grid, done)
    execute(held_out, done, args.cache, args.jobs, "held-out")
    refresh(cases, done)
    summary = summarize(cases, done)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps({"version": 3, "grid": args.grid, "finalists": FINALISTS, "cases": summary},
                                   indent=1, default=str))
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
