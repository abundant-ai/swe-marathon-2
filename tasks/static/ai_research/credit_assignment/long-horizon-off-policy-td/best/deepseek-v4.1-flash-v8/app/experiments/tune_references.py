"""Tune each reference learner's settings on a selection seed, per instance.

For every instance and reference we run the reference's fixed grid on one
selection seed and keep the setting with the lowest mean excess error over the
checkpoints.  Chosen settings and the whole grid are written to
``results/tuning.json``.
"""

from __future__ import annotations

import argparse
import json
import sys

from common import RESULTS, make_instance, parallel_map, reference_grid, write_json

TUNE_INSTANCES = [
    ("key_door", dict(length=50, n_distractors=2, noise=0.0, gamma=0.99, epsilon=0.3, feature="one_hot")),
    ("umbrella", dict(length=50, n_distractors=2, noise=1.0, gamma=0.99, epsilon=0.3, feature="one_hot")),
    ("discount_chain", dict(n_chains=4, max_delay=60, noise=0.0, gamma=0.98, epsilon=0.3, feature="one_hot")),
    ("sparse_random", dict(num_states=200, num_actions=3, feature="one_hot", horizon=500, gamma=0.95)),
    ("baird", dict(spokes=6, gamma=0.99)),
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--budget", type=int, default=50_000)
    ap.add_argument("--selection-seed", type=int, default=123)
    ap.add_argument("--out", default="tuning.json")
    args = ap.parse_args()

    refs = ["q_lambda", "tree_backup", "retrace", "gq", "emphatic", "lstd", "target_network"]
    jobs = []
    for family, kw in TUNE_INSTANCES:
        inst = make_instance(family, **kw)
        for name in refs:
            for settings in reference_grid(name):
                jobs.append((inst, name, settings, "evaluation", args.budget, args.selection_seed, "ref"))

    print(f"running {len(jobs)} tuning jobs ...", flush=True)
    results = parallel_map(jobs)
    grouped: dict = {}
    for r in results:
        key = json.dumps({"instance": r.get("instance"), "name": r["name"], "settings": r["settings"]}, sort_keys=True)
        grouped.setdefault(key, []).append(r)

    chosen = {}
    for key, rs in grouped.items():
        spec = json.loads(key)
        good = [r for r in rs if not r["diverged"]]
        pick = min(good, key=lambda r: r["area"]) if good else None
        chosen[key] = {"diverged_all": not good, "chosen": pick["settings"] if pick else None,
                       "best_area": pick["area"] if pick else None,
                       "grid": [{"settings": r["settings"], "area": r["area"], "diverged": r["diverged"]} for r in rs]}
    write_json(args.out, chosen)
    for key, v in chosen.items():
        spec_j = json.loads(key)
        print(spec_j["instance"], spec_j["name"], "->", v["chosen"], "area", v["best_area"], flush=True)


if __name__ == "__main__":
    main()
