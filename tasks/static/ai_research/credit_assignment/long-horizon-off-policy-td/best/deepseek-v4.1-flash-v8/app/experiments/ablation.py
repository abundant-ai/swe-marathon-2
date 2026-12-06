"""Ablations isolating each design choice.

Each variant changes exactly one part of BAL-TD:
  full    : the shipped configuration;
  no_solve: replace the batch solve with a semi-gradient step (theta += alpha*(b-A theta));
  no_prune: no trace pruning/cap;
  rho     : use lambda*rho coefficients instead of Retrace;
  lam1    : lambda = 1 (Monte-Carlo returns);
  short   : lambda = 0.5 (short trace);
  ridge0  : ridge = 0 (no regularisation);
  dense   : dense accumulation everywhere.
"""

from __future__ import annotations

import argparse

import numpy as np

from common import make_instance, parallel_map, write_json
from credit_lab import runner


def variants():
    from td_learner.config import LearnerConfig
    from td_learner.learner import LSTDLambdaLearner
    base = LearnerConfig()
    out = {}
    out["full"] = lambda s, m: LSTDLambdaLearner(s, m, base)
    out["no_prune"] = lambda s, m: LSTDLambdaLearner(
        s, m, LearnerConfig(trace_prune=0.0, max_trace_slots=10**9))
    out["rho"] = lambda s, m: LSTDLambdaLearner(s, m, LearnerConfig(retrace=False))
    out["lam1"] = lambda s, m: LSTDLambdaLearner(s, m, LearnerConfig(lam=1.0 - 1e-9))
    out["short"] = lambda s, m: LSTDLambdaLearner(s, m, LearnerConfig(lam=0.5))
    out["ridge0"] = lambda s, m: LSTDLambdaLearner(s, m, LearnerConfig(ridge=0.0))
    out["no_solve"] = lambda s, m: LSTDLambdaLearner(s, m, LearnerConfig(semi_gradient_alpha=0.5))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--budget", type=int, default=100_000)
    ap.add_argument("--seeds", type=int, default=2)
    ap.add_argument("--out", default="ablation.json")
    args = ap.parse_args()

    cases = [
        ("key_door", dict(length=100, n_distractors=3, noise=0.2, gamma=0.99, epsilon=0.3, feature="tile", seed=2)),
        ("discount_chain", dict(n_chains=4, max_delay=60, noise=0.0, gamma=0.98, epsilon=0.3, feature="one_hot")),
        ("baird", dict(spokes=6, gamma=0.99)),
    ]
    jobs, meta = [], []
    vs = variants()
    for family, kw in cases:
        inst = make_instance(family, **kw)
        for seed in range(args.seeds):
            for vname, factory in vs.items():
                # wrap factory as a zero-arg-per-call to reuse parallel_map
                jobs.append((inst, f"abl_{vname}", {}, "evaluation", args.budget, seed, "abl"))
                meta.append((family, kw, vname, factory))
    print(f"running {len(jobs)} ablation jobs ...", flush=True)

    # run in-process with a small pool over variant names
    results = []
    for inst, name, settings, mode, budget, seed, _ in jobs:
        vname = name[len("abl_"):]
        try:
            r = runner.run(inst, vs[vname], mode, budget, seed=seed)
            results.append({"name": vname, "area": float(r.area()), "diverged": bool(r.diverged),
                            "metric": [float(x) for x in r.metric], "seed": seed})
        except Exception as exc:
            results.append({"name": vname, "area": float("inf"), "diverged": True,
                            "metric": [], "seed": seed, "error": str(exc)[:120]})
        print("done", vname, "seed", seed, flush=True)
    out = {"runs": []}
    for (family, kw, vname, _), r in zip(meta, results):
        r.update(family=family, params=kw)
        out["runs"].append(r)
    write_json(args.out, out)
    summary = {}
    for r in out["runs"]:
        key = f"{r['family']}:{r['params']}"
        summary.setdefault(key, {}).setdefault(r["name"], []).append(r["area"])
    for key, per in summary.items():
        print(key)
        for name, vals in sorted(per.items(), key=lambda kv: np.mean(kv[1])):
            print(f"    {name:12s} mean_area={np.mean(vals):.4g}")


if __name__ == "__main__":
    main()
