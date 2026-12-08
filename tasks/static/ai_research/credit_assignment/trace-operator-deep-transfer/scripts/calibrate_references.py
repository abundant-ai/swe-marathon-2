"""Measure the reference results stored in ``tests/private/references.json``.

For each tabular case, Retrace(λ) and RBIS(λ) are run over a λ grid with the
trusted learner on the case's seeds; the stored E_B is the smaller mean area
of the two tuned operators. For each deep instance, a uniform-random policy
gives R_rand, and every reference configuration in the grid is trained on
the instance's seeds; R_best is the largest mean final return.

The tuning uses the graded seeds themselves, which favors the references.

    python scripts/calibrate_references.py [--part tabular|deep|workload|all] [--workers 1]

The profile (dev or full) is read from ``cases.json``. The full profile's deep
grid needs the A100 and has not been run.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "common"), str(ROOT / "tests")]

from verifier.jobs import Job, run_jobs  # noqa: E402
from verifier.source import BENCHMARK  # noqa: E402

PRIVATE = ROOT / "tests" / "private"
PATHS = [str(ROOT / "common"), str(ROOT / "tests")]
MIN_GAP = json.loads((ROOT / "tests" / "verifier" / "grade_config.json").read_text())["scoring"]["deep_min_gap"]
TABULAR_GRID = {"dev": [0.8, 0.9, 0.95, 1.0], "full": [0.5, 0.7, 0.8, 0.9, 0.95, 0.98, 1.0]}
TABULAR_SAFE = ("retrace", "rbis")
DEEP_GRID = {
    "dev": [("retrace", 0.95), ("peng", 0.9), ("n_step", 3)],
    "full": [(name, lam) for name in ("retrace", "rbis", "tree_backup", "peng", "q_lambda")
             for lam in (0.8, 0.9, 0.95, 0.99)] + [("n_step", n) for n in (3, 5, 10, 20)] + [("one_step", None)],
}


def _load(name: str) -> dict:
    path = PRIVATE / name
    return json.loads(path.read_text()) if path.is_file() else {}


def _save(references: dict) -> None:
    (PRIVATE / "references.json").write_text(json.dumps(references, indent=1))


def tabular(cases: dict, references: dict, workers: int) -> None:
    """Tune Retrace and RBIS on every tabular case."""
    grid = TABULAR_GRID[cases["profile"]]
    jobs = [Job(f"{case['name']}|{name}|{lam}", "verifier.work:tabular_job",
                {"reference": [name, lam], "instance": case["instance"], "seeds": case["seeds"],
                 "steps": case["steps"]}, 7200, submitted=False)
            for case in cases["tabular"] for name in TABULAR_SAFE for lam in grid]
    tic = time.time()
    results = run_jobs(jobs, PATHS, workers, list(range(workers)))
    out = {}
    for job, result in zip(jobs, results, strict=True):
        case, name, lam = job.name.split("|")
        entry = out.setdefault(case, {"all": {}})
        entry["all"][f"{name}({lam})"] = {"area": float(np.mean(result.value["area"])),
                                          "seeds": result.value["area"], "seconds": result.value["seconds"]}
    for case, entry in out.items():
        best = min(entry["all"], key=lambda k: entry["all"][k]["area"])
        entry.update(best=best, area=entry["all"][best]["area"])
        print(f"{case}: {best} area {entry['area']:.4g}")
    references["tabular"] = out
    references.setdefault("provenance", {})["tabular"] = {"grid": grid, "operators": list(TABULAR_SAFE),
                                                         "seconds": time.time() - tic}


def deep(cases: dict, references: dict, workers: int) -> None:
    """Random-policy returns and the best reference for every deep instance."""
    grid = DEEP_GRID[cases["profile"]]
    instances = cases["deep"]["standard"] + cases["deep"]["delay"]
    jobs = [Job(f"{case['name']}|random|", "verifier.work:random_job", {"instance": case["instance"],
                                                                         "episodes": 256, "seed": 0}, 7200,
                submitted=False) for case in instances]
    jobs += [Job(f"{case['name']}|{name}|{param}", "verifier.work:deep_job",
                 {"reference": [name, param], "instance": case["instance"], "seeds": case["seeds"],
                  "steps": case["steps"], "final_fraction": 0.1}, 4 * 86400, submitted=False)
             for case in instances for name, param in grid]
    tic = time.time()
    results = run_jobs(jobs, PATHS, workers, list(range(workers)))
    out: dict = {}
    for job, result in zip(jobs, results, strict=True):
        case, name, param = job.name.split("|")
        entry = out.setdefault(case, {"all": {}})
        if name == "random":
            entry["random"] = result.value["mean"]
        else:
            final = np.asarray(result.value["final"], dtype=float)
            entry["all"][f"{name}({param})"] = {"mean": float(np.nanmean(final)) if np.isfinite(final).any()
                                                else float("nan"), "final": final.tolist(),
                                                "seconds": result.value["seconds"]}
    for case, entry in out.items():
        best = max(entry["all"], key=lambda k: np.nan_to_num(entry["all"][k]["mean"], nan=-np.inf))
        entry.update(best_operator=best, best=entry["all"][best]["mean"])
        print(f"{case}: random {entry['random']:.3f}, best {best} {entry['best']:.3f}")
        if entry["best"] - entry["random"] < MIN_GAP:
            print(f"WARNING {case}: no reference beats random by {MIN_GAP}; z is not anchored at the best "
                  "reference here. Drop or replace this instance before a graded release.")
    references["deep"] = out
    references.setdefault("provenance", {})["deep"] = {"grid": [list(g) for g in grid],
                                                      "seconds": time.time() - tic}


def workload(references: dict) -> None:
    """Time the machine-speed workload (Retrace targets on the benchmark batch) on one core."""
    (result,) = run_jobs([Job("workload", "verifier.work:benchmark_job",
                              {"spec": BENCHMARK["spec"], "windows": BENCHMARK["windows"],
                               "length": BENCHMARK["length"]}, 600, submitted=False)], PATHS, 1, [0])
    references.setdefault("provenance", {})["workload_seconds"] = result.value["workload"]
    print(f"workload {result.value['workload']:.4f} s; copy it to grade_config.json limits.reference_workload_seconds")


def main() -> int:
    """Run the chosen parts and update ``references.json``."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--part", choices=("tabular", "deep", "workload", "all"), default="all")
    parser.add_argument("--workers", type=int, default=1)
    args = parser.parse_args()
    cases, references = _load("cases.json"), _load("references.json")
    if references.get("salt") not in (None, cases["salt"]):
        references = {}
    references["salt"] = cases["salt"]
    references["profile"] = cases["profile"]
    if args.part in ("workload", "all"):
        workload(references)
        _save(references)
    if args.part in ("tabular", "all"):
        tabular(cases, references, args.workers)
        _save(references)
    if args.part in ("deep", "all"):
        deep(cases, references, args.workers)
        _save(references)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
