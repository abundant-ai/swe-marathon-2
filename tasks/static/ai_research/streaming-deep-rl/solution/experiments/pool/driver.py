"""Run a grid of learner variants in parallel and append one JSON line per run."""

import argparse
import json
import multiprocessing
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

os.environ.setdefault("JAX_PLATFORMS", "cpu")
os.environ.setdefault(
    "XLA_FLAGS", "--xla_cpu_multi_thread_eigen=false intra_op_parallelism_threads=1"
)
os.environ.setdefault("OMP_NUM_THREADS", "1")


def work(job):
    variants_dir, learner, task, seed, steps, pseed, regime = job
    sys.path.insert(0, variants_dir)
    from runner.__main__ import run_one

    try:
        rec = run_one((learner, task, seed, steps, pseed, regime))
    except Exception as error:  # noqa: BLE001  a variant that fails to build is a result too
        return {
            "learner": learner,
            "task": task,
            "seed": seed,
            "regime": regime,
            "score": None,
            "failure": f"{type(error).__name__}: {error}"[:500],
        }
    total = rec["total_steps"]
    bins = [[] for _ in range(20)]
    for end, ret in rec.pop("episodes"):
        bins[min(19, int(20 * (end - 1) / total))].append(ret)
    rec["curve"] = [round(sum(b) / len(b), 2) if b else None for b in bins]
    rec["regime"] = regime
    return rec


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--variants", required=True)
    p.add_argument("--names", nargs="+", required=True)
    p.add_argument("--tasks", nargs="+", required=True)
    p.add_argument(
        "--regimes", nargs="+", default=["dropouts", "late_rewards", "change"]
    )
    p.add_argument("--seeds", nargs="+", type=int, default=[0, 1])
    p.add_argument("--steps", type=int, default=None)
    p.add_argument("--jobs", type=int, default=os.cpu_count())
    p.add_argument("--deadline", type=float, default=5.3 * 3600)
    p.add_argument("--out", required=True)
    a = p.parse_args()
    start = time.time()
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    done = set()
    if out.exists():
        for line in out.read_text().splitlines():
            r = json.loads(line)
            done.add((r["learner"], r["task"], r["seed"], r["regime"]))
    jobs = [
        (
            a.variants,
            n,
            t,
            s,
            a.steps,
            (1000 + s if r != "clean" else None),
            (None if r == "clean" else r),
        )
        for s in a.seeds
        for t in a.tasks
        for r in a.regimes
        for n in a.names
        if (n, t, s, (None if r == "clean" else r)) not in done
    ]
    ctx = multiprocessing.get_context("spawn")
    with (
        ProcessPoolExecutor(
            max_workers=a.jobs, mp_context=ctx, max_tasks_per_child=1
        ) as pool,
        out.open("a") as f,
    ):
        futures = [pool.submit(work, j) for j in jobs]
        try:
            for fut in as_completed(
                futures, timeout=max(1.0, a.deadline - (time.time() - start))
            ):
                f.write(json.dumps(fut.result()) + "\n")
                f.flush()
        except TimeoutError:
            f.flush()
            os._exit(0)


if __name__ == "__main__":
    main()
