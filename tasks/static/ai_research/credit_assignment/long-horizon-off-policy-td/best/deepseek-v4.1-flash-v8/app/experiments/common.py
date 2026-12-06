"""Shared helpers for the experiments: instances, reference tuning, parallel runs."""

from __future__ import annotations

import json
import os

# The contract times a single CPU core; force single-threaded math so that
# parallel experiment workers do not oversubscribe the machine.
for _v in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS",
           "NUMEXPR_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"):
    os.environ.setdefault(_v, "1")
from dataclasses import dataclass
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent
RESULTS = ROOT / "results"
RESULTS.mkdir(exist_ok=True)

# Feature kinds and families used across the experiments.
FEATURES = ["one_hot", "tile", "random", "aliased"]


def make_instance(family: str, **kwargs):
    """Build an instance from a family name."""
    from credit_lab import envs
    return getattr(envs, family)(**kwargs)


def reference_grid(name: str) -> list[dict]:
    """Small, fixed search grid of settings for each reference learner."""
    grids = {
        "q_lambda": [{"alpha": a, "lam": l} for a in (0.3,) for l in (0.9,)],
        "tree_backup": [{"alpha": a, "lam": l} for a in (0.3,) for l in (0.9,)],
        "retrace": [{"alpha": a, "lam": l} for a in (0.3,) for l in (0.9,)],
        "truncated_is": [{"alpha": a, "lam": l} for a in (0.3,) for l in (0.95,)],
        "rbis": [{"alpha": a, "lam": l} for a in (0.3,) for l in (0.9,)],
        "gq": [{"alpha": a, "beta": b, "lam": l}
               for a, b in ((0.05, 0.05),) for l in (0.0, 0.9)],
        "emphatic": [{"alpha": a, "lam": l} for a in (0.05,) for l in (0.9,)],
        "lstd": [{"lam": l, "retrace": r} for l in (0.5, 0.9) for r in (False, True)],
        "target_network": [{"alpha": a, "lam": l} for a in (0.6,) for l in (0.95,)],
    }
    return grids[name]


def run_one(args):
    """Run a single (instance, factory-name, settings, mode, budget, seed)."""
    import signal
    import sys
    sys.path.insert(0, str(ROOT.parent))
    from credit_lab import runner
    from credit_lab.references import reference
    inst, name, settings, mode, budget, seed, learner = args

    class _Timeout(Exception):
        pass

    def _handler(signum, frame):
        raise _Timeout()

    if learner == "ours":
        from td_learner import make_learner
        factory = make_learner
    else:
        factory = reference(name, **settings)
    budget_or_timeout = os.environ.get("JOB_TIMEOUT")
    old = None
    if budget_or_timeout:
        old = signal.signal(signal.SIGALRM, _handler)
        signal.setitimer(signal.ITIMER_REAL, float(budget_or_timeout))
    try:
        r = runner.run(inst, factory, mode, budget, seed=seed)
    except Exception as exc:  # e.g. LSTD's feature_dim limit or a timeout
        return {"name": name, "settings": settings, "mode": mode, "budget": budget,
                "seed": seed, "area": float("inf"), "diverged": True,
                "instance": getattr(inst, "name", str(inst)),
                "metric": [], "steps": [], "error": str(exc)[:200], "reference_returns": None}
    finally:
        if old is not None:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, old)
    return {
        "name": name, "settings": settings, "mode": mode, "budget": budget,
        "seed": seed, "area": float(r.area()), "diverged": bool(r.diverged),
        "instance": getattr(inst, "name", str(inst)),
        "metric": [float(x) for x in r.metric], "steps": [int(x) for x in r.steps],
        "reference_returns": None if r.reference_returns is None else list(r.reference_returns),
    }


def parallel_map(args_list, workers=None):
    """Map ``run_one`` over a list, returning results (DummyPool if 1 worker)."""
    import multiprocessing as mp
    workers = workers or min(4, os.cpu_count() or 1)
    if workers <= 1:
        return [run_one(a) for a in args_list]
    with mp.get_context("fork").Pool(workers) as pool:
        return pool.map(run_one, args_list)


def write_json(name: str, obj) -> None:
    (RESULTS / name).write_text(json.dumps(obj, indent=1))


def load_tuning(name: str = "tuning.json"):
    """Load the reference tuning results from ``results/``."""
    p = RESULTS / name
    if not p.exists():
        return {}
    return json.loads(p.read_text())
