"""Stability and accuracy on the counterexample family, with variants.

Compares our learner with each reference on Baird's star, the
Tsitsiklis-Van Roy example, Kolter's example, and a set of freshly drawn
random counterexamples, and additionally on adversarial variants we construct.
"""

from __future__ import annotations

import argparse
import json

import numpy as np

from common import make_instance, parallel_map, reference_grid, write_json, load_tuning
from credit_lab import envs


def build_cases():
    cases = []
    for s in range(4):
        cases.append((f"random_cex_{s}", envs.random_counterexample(s), 60_000))
    for sp in (4, 6, 8, 10):
        cases.append((f"baird_{sp}", envs.baird(sp, 0.99), 60_000))
    for g in (0.95, 0.99, 0.999):
        cases.append((f"two_state_g{g}", envs.two_state(g), 60_000))
    for ratio, w in ((1.05, 0.5), (1.2, 0.3), (1.5, 0.2), (0.9, 0.7)):
        cases.append((f"kolter_r{ratio}_w{w}", envs.kolter(0.99, ratio=ratio, start_weight=w), 60_000))
    # adversarial variants: scaled features and scaled discount
    cases.append(("baird_scale10", envs.baird(6, 0.99, scale=10.0), 60_000))
    cases.append(("baird_scale0.1", envs.baird(6, 0.99, scale=0.1), 60_000))
    return cases


REFS = ["q_lambda", "tree_backup", "retrace", "gq", "emphatic", "lstd", "target_network"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, default=3)
    ap.add_argument("--out", default="stability.json")
    args = ap.parse_args()
    cases = build_cases()

    jobs, meta = [], []
    import os
    from common import load_tuning
    tuning = load_tuning()
    def pick(ref):
        cand = [json.loads(k)["settings"] for k, val in tuning.items()
                if json.loads(k)["name"] == ref and val.get("chosen")]
        return cand[0] if cand else reference_grid(ref)[0]
    for name, inst, budget in cases:
        for seed in range(args.seeds):
            jobs.append((inst, "ours", {}, "evaluation", budget, seed, "ours"))
            meta.append((name, "ours"))
            for ref in REFS:
                settings = pick(ref)
                jobs.append((inst, ref, settings, "evaluation", budget, seed, "ref"))
                meta.append((name, ref, settings))
    print(f"running {len(jobs)} stability jobs ...", flush=True)
    results = parallel_map(jobs)

    out = {"runs": []}
    for m, r in zip(meta, results):
        r["case"] = m[0]
        r["learner"] = m[1]
        if len(m) > 2:
            r["settings"] = m[2]
        out["runs"].append(r)
    write_json(args.out, out)

    # Per-case: worst-case last-5 excess error per learner, and chosen reference.
    summary = {}
    for r in out["runs"]:
        key = r["case"]
        name = r["learner"] if r["learner"] == "ours" else r["name"]
        s = summary.setdefault(key, {}).setdefault(name, [])
        if r["diverged"] or not r["metric"]:
            s.append(float("inf"))
        else:
            s.append(max(r["metric"][-5:]))
    lines = []
    for case, per in summary.items():
        lines.append(case)
        for name, vals in sorted(per.items(), key=lambda kv: max(kv[1])):
            lines.append(f"    {name:26s} worst_last5={max(vals):.4g} n_div={sum(1 for v in vals if not np.isfinite(v))}/{len(vals)}")
    (open("results/stability_summary.txt", "w")).write("\n".join(lines))
    print("\n".join(lines), flush=True)


if __name__ == "__main__":
    main()
