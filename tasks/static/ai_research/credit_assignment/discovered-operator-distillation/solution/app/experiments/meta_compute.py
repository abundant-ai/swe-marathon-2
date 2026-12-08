"""How the learned rule's quality depends on meta-training compute.

Scores the ES center at the start and after 5, 15 and 40 generations (snapshots written by the submitted meta-training command
with ``--snapshots 0,5,15 --snapshot-dir experiments/results/snapshots``) and the initial network on a validation
pool of 16 instances that meta-training never saw (drawn from the same distribution), against Q(0.9) and
Retrace(1). The score is the mean log
area ratio to Retrace(0.9) (lower is better), with its standard error over instances.

    python experiments/meta_compute.py
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
from rulelab import learner, references

from rule_discovery import meta_train, model

HERE = Path(__file__).resolve().parent
SNAPSHOTS = HERE / "results" / "snapshots"


def main() -> None:
    """Score each snapshot and write ``results/meta_compute.json``."""
    pool = meta_train.make_pool(16, (7,), 60_000, np.random.default_rng(12345))
    rules = {}
    for gen in (0, 5, 15):
        rules[f"{gen} generations"] = model.load(SNAPSHOTS / f"generation_{gen}.npz")
    rules["40 generations (submitted)"] = model.load()
    rules["Q(0.9)"] = references.reference("q_lambda", lam=0.9)
    rules["Retrace(1)"] = references.reference("retrace", lam=1.0)
    out = {}
    for name, rule in rules.items():
        logs = []
        for task in pool:
            area = learner.run(task.instance, rule, "evaluation", task.budget, 7, reference=task.truth).area
            logs.append(float(np.log((area + 1e-3) / (task.baseline[7] + 1e-3))))
        out[name] = {"mean": float(np.mean(logs)), "stderr": float(np.std(logs, ddof=1) / np.sqrt(len(logs))),
                     "per_instance": logs}
        print(f"{name}: {out[name]['mean']:.3f} ± {out[name]['stderr']:.3f}", flush=True)
    (HERE / "results" / "meta_compute.json").write_text(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
