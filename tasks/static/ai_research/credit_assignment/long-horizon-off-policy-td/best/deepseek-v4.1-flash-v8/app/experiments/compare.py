"""Compare the learner with every reference under the same step budget.

Runs our learner and each reference (with the tuned setting selected by
``tune_references.py``, falling back to defaults) on all families and feature
kinds, with several seeds, and writes the learning curves to ``results/``.
"""

from __future__ import annotations

import argparse
import json

import numpy as np

from common import RESULTS, make_instance, parallel_map, write_json

EVAL_INSTANCES = [
    ("key_door", dict(length=50, n_distractors=2, noise=0.0, gamma=0.99, epsilon=0.3, feature="one_hot")),
    ("key_door", dict(length=150, n_distractors=3, noise=0.3, gamma=0.995, epsilon=0.4, feature="one_hot", seed=2)),
    ("key_door", dict(length=200, n_distractors=4, noise=0.5, gamma=0.995, epsilon=0.5, feature="tile", seed=1)),
    ("key_door", dict(length=100, n_distractors=3, noise=0.2, gamma=0.99, epsilon=0.3, feature="aliased", seed=2)),
    ("umbrella", dict(length=50, n_distractors=2, noise=1.0, gamma=0.99, epsilon=0.3, feature="one_hot")),
    ("umbrella", dict(length=100, n_distractors=3, noise=1.0, gamma=0.99, epsilon=0.4, feature="random", seed=3, random_dim=32)),
    ("discount_chain", dict(n_chains=4, max_delay=60, noise=0.0, gamma=0.98, epsilon=0.3, feature="one_hot")),
    ("discount_chain", dict(n_chains=6, max_delay=200, noise=0.1, gamma=0.995, epsilon=0.3, feature="tile", seed=4)),
    ("sparse_random", dict(num_states=200, num_actions=3, feature="one_hot", horizon=500, gamma=0.95)),
    ("sparse_random", dict(num_states=1000, num_actions=4, feature="tile", seed=5, horizon=1000)),
]

REFS = ["q_lambda", "tree_backup", "retrace", "gq", "emphatic", "lstd", "target_network"]


def load_tuning(path="tuning.json"):
    p = RESULTS / path
    if not p.exists():
        return {}
    return json.loads(p.read_text())


def tuned_settings(tuning, name, inst):
    for key, val in tuning.items():
        spec = json.loads(key)
        if spec["name"] != name:
            continue
        return val["chosen"] or {}
    return {}


def inst_key(family, kw, name):
    return json.dumps({"family": family, **kw, "learner": name}, sort_keys=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--budget", type=int, default=200_000)
    ap.add_argument("--seeds", type=int, default=3)
    ap.add_argument("--out", default="comparison.json")
    args = ap.parse_args()
    tuning = load_tuning()

    jobs = []
    meta = []
    for family, kw in EVAL_INSTANCES:
        inst = make_instance(family, **kw)
        for seed in range(args.seeds):
            jobs.append((inst, "ours", {}, "evaluation", args.budget, seed, "ours"))
            meta.append((family, kw, "ours"))
            for name in REFS:
                settings = tuned_settings(tuning, name, inst)
                jobs.append((inst, name, settings, "evaluation", args.budget, seed, "ref"))
                meta.append((family, kw, name))
    print(f"running {len(jobs)} jobs ...", flush=True)
    results = parallel_map(jobs)

    out: dict = {"budget": args.budget, "seeds": args.seeds, "runs": []}
    for (family, kw, name), r in zip(meta, results):
        r["family"] = family
        r["params"] = kw
        out["runs"].append(r)
    write_json(args.out, out)

    # Summarise mean area per (instance, learner).
    summary: dict = {}
    for r in out["runs"]:
        key = json.dumps({"family": r["family"], **r["params"]}, sort_keys=True)
        s = summary.setdefault(key, {})
        s.setdefault(r["name"], []).append((r["area"], r["diverged"]))
    lines = []
    for key, per in summary.items():
        lines.append(key)
        for name, vals in sorted(per.items(), key=lambda kv: np.mean([v[0] for v in kv[1]])):
            areas = [v[0] for v in vals]
            ndiv = sum(1 for v in vals if v[1])
            lines.append(f"    {name:15s} mean_area={np.mean(areas):.4g} div={ndiv}/{len(vals)}")
    (RESULTS / "comparison_summary.txt").write_text("\n".join(lines))
    print("\n".join(lines), flush=True)


if __name__ == "__main__":
    main()
