"""Tune every reference rule on every graded cell and write ``tests/private/references.json``.

Stage 1 runs every grid point of every reference on each cell's first seed.
Stage 2 reruns the best grid point of each reference name on all of the cell's
seeds and keeps the best mean. Every run is cached in
``experiment/calibration_cache.jsonl`` so an interrupted or extended
calibration reuses earlier runs. The stored entry has the winner, its mean
(``best_area`` or ``best_return``) and its value per seed, so that a quick
evaluation on fewer seeds compares like with like.

Runs single-threaded; pass ``--jobs`` for parallel processes.

    python scripts/calibrate_references.py                 # full grid
    python scripts/calibrate_references.py --grid small    # a few points, for a smoke test
    python scripts/calibrate_references.py --cells kd-mid,um-mid --out /tmp/x.json
"""

from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import sys
import time
from itertools import product
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "common"), str(ROOT / "tests")]

import numpy as np  # noqa: E402
from rulelab import exact, learner, references  # noqa: E402

from verifier.cases import Cell, cells  # noqa: E402

LAMS = (0.0, 0.5, 0.8, 0.9, 0.95, 1.0)
GRIDS = {
    "full": {
        "n_step": [{"n": n} for n in (1, 2, 4, 8, 16, 32)],
        "q_lambda": [{"lam": x} for x in LAMS],
        "tree_backup": [{"lam": x} for x in LAMS],
        "retrace": [{"lam": x} for x in LAMS],
        "rbis": [{"lam": x} for x in LAMS],
        "truncated_is": [{"lam": x, "clip": c} for x, c in product((0.9, 1.0), (1.5, 2.0, 4.0))],
        "vtrace": [{"lam": x, "rho_bar": r, "c_bar": 1.0} for x, r in product((0.9, 1.0), (1.0, 2.0))],
    },
    "small": {
        "n_step": [{"n": 4}],
        "retrace": [{"lam": 0.9}, {"lam": 1.0}],
        "tree_backup": [{"lam": 0.9}],
        "q_lambda": [{"lam": 0.8}],
    },
}
SECOND_STAGE = 1
CACHE = ROOT / "experiment" / "calibration_cache.jsonl"


def cell_key(cell: Cell) -> str:
    """A digest of everything that determines a run except the rule and seed."""
    import hashlib
    spec = {"family": cell.family, "params": cell.params, "mode": cell.mode, "budget": cell.budget}
    return hashlib.sha256(json.dumps(spec, sort_keys=True).encode()).hexdigest()[:16]


def load_cache() -> dict[tuple[str, str, str, int], tuple[float, float]]:
    """Earlier runs, keyed by (cell digest, rule name, params JSON, seed)."""
    out = {}
    if CACHE.exists():
        for line in CACHE.read_text().splitlines():
            r = json.loads(line)
            out[(r["cell"], r["name"], r["params"], r["seed"])] = (r["area"], r["return"])
    return out


def measure(task: tuple[Cell, str, dict, int]) -> tuple[str, str, str, int, float, float, float]:
    """Run one reference configuration on one cell and seed; returns its area and normalized return."""
    cell, name, params, seed = task
    inst = cell.instance()
    truth = exact.truth(inst, cell.mode)
    started = time.time()
    try:
        res = learner.run(inst, references.reference(name, **params), cell.mode, cell.budget, seed, reference=truth)
        area = float(res.area)
        ret = learner.normalized_return(res.greedy_return, truth) if cell.mode == "control" else float("nan")
    except Exception as exc:  # noqa: BLE001 - a reference that diverges counts as failed
        print(f"  {cell.id} {name} {params} failed: {exc}", flush=True)
        area, ret = float("inf"), float("-inf")
    return cell.id, name, json.dumps(params, sort_keys=True), seed, area, ret, time.time() - started


def score(area: float, ret: float, mode: str) -> float:
    """Lower is better: area in evaluation, negative normalized return in control."""
    return -ret if mode == "control" else area


def run_all(tasks: list, by_id: dict[str, Cell], run, label: str) -> dict:
    """Results of ``tasks``, from the cache where possible; new results are appended to the cache."""
    cache = load_cache()
    out, todo = {}, []
    for c, n, p, s in tasks:
        key = (cell_key(c), n, json.dumps(p, sort_keys=True), s)
        if key in cache:
            out[(c.id, n, key[2], s)] = cache[key]
        else:
            todo.append((c, n, p, s))
    started = time.time()
    with CACHE.open("a") as handle:
        for i, (cid, name, params, seed, area, ret, secs) in enumerate(run(measure, todo)):
            out[(cid, name, params, seed)] = (area, ret)
            handle.write(json.dumps({"cell": cell_key(by_id[cid]), "id": cid, "name": name, "params": params,
                                     "seed": seed, "area": area, "return": ret, "seconds": secs}) + "\n")
            handle.flush()
            if i % 25 == 0:
                print(f"{label}: {i + 1}/{len(todo)} new ({time.time() - started:.0f}s) {cid} {name} {params} "
                      f"area {area:.3f} return {ret:.3f} [{secs:.1f}s]", flush=True)
    return out


def calibrate(all_cells: list[Cell], grid: dict, jobs: int) -> dict:
    """Two-stage tuning; returns the references.json ``cells`` mapping."""
    by_id = {c.id: c for c in all_cells}
    pool = mp.get_context("fork").Pool(jobs) if jobs > 1 else None
    run = pool.imap_unordered if pool else map
    stage1 = [(c, n, p, c.seeds[0]) for c in all_cells for n, ps in grid.items() for p in ps]
    first = {(cid, n, p): score(a, r, by_id[cid].mode)
             for (cid, n, p, _s), (a, r) in run_all(stage1, by_id, run, "stage 1").items()}
    stage2 = []
    for c in all_cells:
        for name in grid:
            ranked = sorted(((v, p) for (cid, n, p), v in first.items() if cid == c.id and n == name))
            stage2 += [(c, name, json.loads(p), s) for _, p in ranked[:SECOND_STAGE] for s in c.seeds]
    seeds: dict[tuple[str, str, str], dict[int, tuple[float, float]]] = {}
    for (cid, name, params, seed), (area, ret) in run_all(stage2, by_id, run, "stage 2").items():
        seeds.setdefault((cid, name, params), {})[seed] = (area, ret)
    if pool:
        pool.close()
    out = {}
    for c in all_cells:
        candidates = []
        for (cid, name, params), per_seed in seeds.items():
            if cid != c.id:
                continue
            areas = [per_seed[s][0] for s in c.seeds]
            rets = [per_seed[s][1] for s in c.seeds]
            candidates.append((score(float(np.mean(areas)), float(np.mean(rets)), c.mode), name, params, areas, rets))
        candidates.sort(key=lambda t: t[0])
        _, name, params, areas, rets = candidates[0]
        per_name = {}
        for v, n, p, a, r in candidates:
            per_name.setdefault(n, {"params": json.loads(p), "mean": -v if c.mode == "control" else v})
        entry = {"best_name": name, "best_params": json.loads(params), "per_reference": per_name}
        if c.mode == "control":
            entry.update(best_return=float(np.mean(rets)), seed_returns={str(s): r for s, r in zip(c.seeds, rets)},
                         best_area=float(np.mean(areas)))
        else:
            entry.update(best_area=float(np.mean(areas)), seed_areas={str(s): a for s, a in zip(c.seeds, areas)})
        out[c.id] = entry
        print(f"{c.id}: best {name} {params} "
              + (f"return {entry['best_return']:.3f}" if c.mode == "control" else f"area {entry['best_area']:.3f}"),
              flush=True)
    return out


def main() -> None:
    """Parse arguments, calibrate, write the file."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--grid", choices=sorted(GRIDS), default="full")
    parser.add_argument("--cells", default="", help="comma-separated cell ids (default: all)")
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--out", type=Path, default=ROOT / "tests" / "private" / "references.json")
    args = parser.parse_args()
    raw = json.loads((ROOT / "tests" / "private" / "cases.json").read_text())
    found = cells(raw, "performance") + cells(raw, "control")
    if args.cells:
        wanted = set(args.cells.split(","))
        found = [c for c in found if c.id in wanted]
    started = time.time()
    result = calibrate(found, GRIDS[args.grid], args.jobs)
    meta = {"grid": args.grid, "grid_points": GRIDS[args.grid], "seconds": time.time() - started,
            "second_stage": SECOND_STAGE}
    args.out.write_text(json.dumps({"meta": meta, "cells": result}, indent=1))
    print(f"wrote {args.out} in {time.time() - started:.0f}s")


if __name__ == "__main__":
    main()
