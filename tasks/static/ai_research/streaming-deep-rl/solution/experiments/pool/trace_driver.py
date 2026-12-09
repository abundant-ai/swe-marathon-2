"""Run a learner whose detectors never fire and record what each detector's criterion did.

One JSON line per run: for every WINDOW steps the largest and smallest value of
each criterion, the true change step, and the episode-return curve.
"""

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
WINDOW = 200


def work(job):
    variants_dir, learner, task, seed, steps, regime = job
    sys.path.insert(0, variants_dir)
    import numpy as np
    from runner.__main__ import build
    from runner.loop import final_score, run_stream

    compiled, t, pres, total, _, _ = build(learner, task, 1000 + seed, steps, regime)
    horizons = (400.0, 800.0, 1600.0, 3200.0)
    floors = (1e-3, 0.05, 0.2)
    pnames = {(h, f): f"profile{int(h)}_{f}" for h in horizons for f in floors}
    lnames = {h: f"level{int(h)}" for h in horizons}
    names = list(pnames.values()) + list(lnames.values())
    hi = {n: np.full(total // WINDOW + 1, -1e30) for n in names}
    lo = {n: np.full(total // WINDOW + 1, 1e30) for n in lnames.values()}
    st = {"cnt": 0.0, "ps": {}, "pf": {}, "ls": 0.0, "lf": {h: 0.0 for h in horizons}}

    def observer(step, s0, s1, o, a, r):
        x = np.abs(np.asarray(o, np.float64)).ravel()
        m = x.mean()
        if m == 0.0:
            return
        g = float(np.log(m))
        i = step // WINDOW
        sr = 1.0 / min(st["cnt"] + 1, 10000.0)
        st["ls"] += sr * (g - st["ls"])
        for f in floors:
            l = np.log(x + f * m)
            l -= l.mean()
            if f not in st["ps"]:
                st["ps"][f] = np.zeros_like(l)
                for h in horizons:
                    st["pf"][(h, f)] = np.zeros_like(l)
            st["ps"][f] += sr * (l - st["ps"][f])
            for h in horizons:
                pf = st["pf"][(h, f)]
                pf += (1.0 / min(st["cnt"] + 1, h)) * (l - pf)
                if step % 10 == 0:
                    n = pnames[(h, f)]
                    hi[n][i] = max(
                        hi[n][i], float(np.sqrt(np.mean((pf - st["ps"][f]) ** 2)))
                    )
        for h in horizons:
            st["lf"][h] += (1.0 / min(st["cnt"] + 1, h)) * (g - st["lf"][h])
            v = st["lf"][h] - st["ls"]
            n = lnames[h]
            hi[n][i] = max(hi[n][i], v)
            lo[n][i] = min(lo[n][i], v)
        st["cnt"] = min(st["cnt"] + 1, 10000.0)

    start = time.time()
    log = run_stream(compiled, t, pres, total, seed, observer)
    bins = [[] for _ in range(20)]
    for end, ret in log.episodes:
        bins[min(19, int(20 * (end - 1) / total))].append(ret)
    return {
        "learner": learner,
        "task": task,
        "seed": seed,
        "regime": regime,
        "total_steps": total,
        "change_step": pres.change_step if pres.after else None,
        "score": final_score(log, total),
        "failure": log.failure,
        "seconds": time.time() - start,
        "curve": [round(sum(b) / len(b), 2) if b else None for b in bins],
        "hi": {n: [round(float(x), 3) for x in hi[n]] for n in names},
        "lo": {n: [round(float(x), 3) for x in lo[n]] for n in lo},
    }


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--variants", required=True)
    p.add_argument("--learner", required=True)
    p.add_argument("--tasks", nargs="+", required=True)
    p.add_argument(
        "--regimes", nargs="+", default=["dropouts", "late_rewards", "change"]
    )
    p.add_argument("--seeds", nargs="+", type=int, default=[0, 1])
    p.add_argument("--steps", type=int, default=None)
    p.add_argument("--jobs", type=int, default=os.cpu_count())
    p.add_argument("--deadline", type=float, default=5.0 * 3600)
    p.add_argument("--out", required=True)
    a = p.parse_args()
    start = time.time()
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    jobs = [
        (a.variants, a.learner, t, s, a.steps, r)
        for s in a.seeds
        for t in a.tasks
        for r in a.regimes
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
                try:
                    f.write(json.dumps(fut.result()) + "\n")
                except Exception as error:  # noqa: BLE001
                    f.write(
                        json.dumps(
                            {"failure": f"{type(error).__name__}: {error}"[:500]}
                        )
                        + "\n"
                    )
                f.flush()
        except TimeoutError:
            f.flush()
            os._exit(0)


if __name__ == "__main__":
    main()
