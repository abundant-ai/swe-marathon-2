"""Control experiments: greedy return relative to optimal and uniform."""

from __future__ import annotations

import argparse

import numpy as np

from common import make_instance, parallel_map, reference_grid, write_json
from credit_lab import exact


def scaled(metric, ref_returns):
    opt, uni = ref_returns
    if opt == uni:
        return [0.0 for _ in metric]
    return [(m - uni) / (opt - uni) for m in metric]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--budget", type=int, default=100_000)
    ap.add_argument("--seeds", type=int, default=3)
    ap.add_argument("--out", default="control.json")
    args = ap.parse_args()

    cases = [
        ("key_door", dict(length=30, n_distractors=2, noise=0.0, gamma=0.95, epsilon=0.3, feature="one_hot")),
        ("key_door", dict(length=150, n_distractors=3, noise=0.2, gamma=0.99, epsilon=0.3, feature="tile", seed=2)),
        ("discount_chain", dict(n_chains=4, max_delay=60, noise=0.0, gamma=0.95, epsilon=0.3, feature="one_hot")),
        ("sparse_random", dict(num_states=200, num_actions=3, feature="one_hot", horizon=500, gamma=0.95)),
        ("sparse_random", dict(num_states=400, num_actions=3, feature="tile", horizon=500, gamma=0.99, seed=7)),
    ]
    refs = ["q_lambda", "tree_backup", "retrace", "gq", "emphatic", "target_network"]

    jobs, meta = [], []
    for family, kw in cases:
        inst = make_instance(family, **kw)
        for seed in range(args.seeds):
            jobs.append((inst, "ours", {}, "control", args.budget, seed, "ours"))
            meta.append((family, kw, "ours", None))
            for ref in refs:
                for settings in reference_grid(ref)[:2]:
                    jobs.append((inst, ref, settings, "control", args.budget, seed, "ref"))
                    meta.append((family, kw, ref, settings))
    print(f"running {len(jobs)} control jobs ...", flush=True)
    results = parallel_map(jobs)

    out = {"runs": []}
    for (family, kw, name, settings), r in zip(meta, results):
        r.update(family=family, params=kw, learner=name, settings=settings)
        if r["metric"] and r["reference_returns"]:
            r["scaled"] = scaled(r["metric"], r["reference_returns"])
        else:
            r["scaled"] = None
        out["runs"].append(r)
    write_json(args.out, out)

    summary = {}
    for r in out["runs"]:
        key = f"{r['family']}:{r['params']}"
        for name in ([r["learner"]] if r["learner"] == "ours" else [r["name"]]):
            vals = summary.setdefault(key, {}).setdefault(name, [])
            vals.append(max(r["scaled"][-5:]) if r["scaled"] else float("nan"))
    lines = []
    for key, per in summary.items():
        lines.append(key)
        for name, vals in sorted(per.items(), key=lambda kv: -np.nanmean(kv[1])):
            lines.append(f"    {name:18s} mean_final_scaled={np.nanmean(vals):.4f}")
    open("results/control_summary.txt", "w").write("\n".join(lines))
    print("\n".join(lines), flush=True)


if __name__ == "__main__":
    main()
