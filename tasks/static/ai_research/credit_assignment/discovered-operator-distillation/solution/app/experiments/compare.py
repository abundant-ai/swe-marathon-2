"""Compare the three submitted rules with tuned reference rules on training-family and self-built instances.

For every instance the references are tuned over a small grid on seed 0, and the
best point of each reference is rerun on all seeds. Results go to
``results/compare.json`` and the figure to ``/app/report/figures/areas.svg``.

    python experiments/compare.py              # about 40 minutes on one CPU core
    python experiments/compare.py --seeds 2    # fewer seeds
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np
from rulelab import envs, exact, learner, references
from rulelab.mdp import Instance

import rule_discovery
from experiments.heldout import HELDOUT

HERE = Path(__file__).resolve().parent
FIGURES = HERE.parent / "report" / "figures"

TRAIN = {
    "key_door L=200 eps=0.5": ("key_door", dict(length=200, n_distractors=4, noise=0.0, gamma=0.999, epsilon=0.5)),
    "umbrella L=100 sigma=0.3": ("umbrella", dict(length=100, noise=0.3, gamma=0.999, epsilon=0.5)),
    "discount_chain 6x200": ("discount_chain", dict(n_chains=6, delay=200, gamma=0.999, epsilon=0.5)),
    "distractor_corridor L=200 A=8": ("distractor_corridor", dict(length=200, n_actions=8, gamma=0.999,
                                                                   epsilon=0.5)),
    "sparse_random S=300 A=4": ("sparse_random", dict(num_states=300, num_actions=4, gamma=0.995, epsilon=0.5)),
}
GRID = {"n_step": [{"n": n} for n in (1, 4, 16)],
        "q_lambda": [{"lam": x} for x in (0.5, 0.9, 1.0)],
        "tree_backup": [{"lam": x} for x in (0.5, 0.9, 1.0)],
        "retrace": [{"lam": x} for x in (0.5, 0.9, 1.0)],
        "rbis": [{"lam": x} for x in (0.5, 0.9, 1.0)],
        "truncated_is": [{"lam": x, "clip": c} for x in (0.9, 1.0) for c in (2.0,)],
        "vtrace": [{"lam": x, "rho_bar": 1.0, "c_bar": 1.0} for x in (0.9, 1.0)]}
BUDGET = 500_000


def runs(inst: Instance, rule, seeds: list[int]) -> list[float]:
    """Error areas of one rule on one instance."""
    truth = exact.truth(inst, "evaluation")
    return [float(learner.run(inst, rule, "evaluation", BUDGET, s, reference=truth).area) for s in seeds]


def compare(name: str, inst: Instance, seeds: list[int]) -> dict:
    """Areas of the three rules and of each tuned reference on one instance."""
    out = {"rules": {}, "references": {}}
    for label, rule in (("learned", rule_discovery.make_learned_rule()),
                        ("faithful", rule_discovery.faithful_operator()),
                        ("safe", rule_discovery.safe_operator())):
        out["rules"][label] = runs(inst, rule, seeds)
    for ref, grid in GRID.items():
        tuned = min(grid, key=lambda p: runs(inst, references.reference(ref, **p), seeds[:1])[0])
        out["references"][ref] = {"params": tuned, "areas": runs(inst, references.reference(ref, **tuned), seeds)}
    best = min(out["references"], key=lambda r: np.mean(out["references"][r]["areas"]))
    out["best_reference"] = best
    print(name, {k: round(float(np.mean(v)), 3) for k, v in out["rules"].items()}, best,
          round(float(np.mean(out["references"][best]["areas"])), 3), flush=True)
    return out


def figure(results: dict, path: Path) -> None:
    """Bar chart of mean area (with standard errors) per instance: learned, faithful, safe, best reference."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    names = list(results)
    labels = ["learned", "faithful", "safe", "best reference"]
    fig, ax = plt.subplots(figsize=(11, 4))
    width = 0.2
    for j, label in enumerate(labels):
        means, errs = [], []
        for n in names:
            r = results[n]
            vals = r["references"][r["best_reference"]]["areas"] if label == "best reference" else r["rules"][label]
            means.append(np.mean(vals))
            errs.append(np.std(vals, ddof=1) / np.sqrt(len(vals)) if len(vals) > 1 else 0)
        ax.bar(np.arange(len(names)) + (j - 1.5) * width, means, width, yerr=errs, label=label)
    ax.set_xticks(np.arange(len(names)), names, rotation=30, ha="right", fontsize=7)
    ax.set_ylabel("area under relative error")
    ax.legend(fontsize=8)
    fig.tight_layout()
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path)


def main() -> None:
    """Run every comparison and write the results and figure."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seeds", type=int, default=3)
    args = parser.parse_args()
    seeds = list(range(args.seeds))
    started = time.time()
    results = {}
    for name, (family, params) in TRAIN.items():
        results[name] = compare(name, envs.make(family, **params, seed=7), seeds)
    for name, build in HELDOUT.items():
        results[name] = compare(name, build(), seeds)
    (HERE / "results").mkdir(exist_ok=True)
    (HERE / "results" / "compare.json").write_text(json.dumps(results, indent=1))
    figure(results, FIGURES / "areas.svg")
    print(f"done in {time.time() - started:.0f}s")


if __name__ == "__main__":
    main()
