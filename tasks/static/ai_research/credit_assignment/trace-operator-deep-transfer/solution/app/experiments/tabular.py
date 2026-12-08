"""Tabular comparison: budgeted traces against tuned references on public instances.

For each instance, every operator in the grid is run on the same seeds with the
credit_lab learner. The area under the error curve (evaluation) or under the
shortfall 1 − R of the normalized greedy return (control) is reported per seed.

    python experiments/tabular.py --steps 60000 --seeds 0 1 2 --out experiments/results/tabular.json
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np
from credit_lab.operators import make_reference
from credit_lab.tabular import control_returns, evaluation_errors, make_instance, run

from trace_op import make_operator

INSTANCES = {
    "key_door-L60-d4-eps0.5": dict(family="key_door", length=60, distractors=4, epsilon=0.5, favor=0.9),
    "key_door-L120-d6-eps0.6": dict(family="key_door", length=120, distractors=6, epsilon=0.6, favor=1.0),
    "umbrella-L40-noise0.2": dict(family="umbrella", length=40, noise=0.2, epsilon=0.5, favor=0.8),
    "discount_chain-c4-d60": dict(family="discount_chain", chains=4, max_delay=60, epsilon=0.4, favor=0.9),
    "key_door-L24-control": dict(family="key_door", mode="control", length=24, distractors=2, epsilon=0.5,
                                 favor=0.6, noise=0.1),
}
OPERATORS = {"budget(B=2)": make_operator, **{f"retrace({lam})": make_reference("retrace", lam)
                                              for lam in (0.8, 0.9, 0.95, 1.0)},
             **{f"rbis({lam})": make_reference("rbis", lam) for lam in (0.8, 0.9, 0.95, 1.0)},
             "tree_backup(0.95)": make_reference("tree_backup", 0.95)}


def area(instance, result) -> np.ndarray:
    """Per-seed mean of the error (evaluation) or return shortfall (control) over checkpoints."""
    curve = evaluation_errors(instance, result) if instance.mode == "evaluation" else \
        np.maximum(0.0, 1.0 - control_returns(instance, result))
    return curve.mean(axis=1)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--steps", type=int, default=60_000)
    parser.add_argument("--seeds", type=int, nargs="+", default=[0, 1, 2])
    parser.add_argument("--out", type=Path, default=Path("experiments/results/tabular.json"))
    args = parser.parse_args()
    out = {}
    for name, params in INSTANCES.items():
        instance = make_instance(seed=0, gamma=0.99, **params)
        out[name] = {}
        for label, factory in OPERATORS.items():
            tic = time.time()
            result = run(instance, factory, args.seeds, args.steps)
            out[name][label] = {"area": area(instance, result).tolist(), "seconds": time.time() - tic}
            print(name, label, np.round(out[name][label]["area"], 4), flush=True)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps({"steps": args.steps, "seeds": args.seeds, "results": out}, indent=1))


if __name__ == "__main__":
    main()
