"""Print the state inventory of a learner for one task shape.

python experiments/inventory.py --learner streamer --task Hopper
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

os.environ.setdefault("JAX_PLATFORMS", "cpu")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "experiments"))
sys.path.insert(0, str(ROOT))

import importlib

import jax
import numpy as np
from runner.budget import param_budget
from runner.specs import RunConfig
from runner.tasks import make_task


def main() -> int:
    """Build the learner for one task and describe every top-level state entry."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--learner", default="streamer")
    parser.add_argument("--task", default="Hopper")
    parser.add_argument("--steps", type=int, default=200_000)
    args = parser.parse_args()

    task = make_task(args.task)
    obs = task.observation_spec
    budget = param_budget(obs, task.action_spec)
    learner = importlib.import_module(args.learner).make_learner(
        obs, task.action_spec, RunConfig(budget, args.steps)
    )
    state = jax.jit(learner.init)(jax.random.PRNGKey(0))
    total = 0
    print(f"{args.task}: budget {budget}, state limit {4 * budget}")
    for key in sorted(state):
        leaves = jax.tree_util.tree_leaves_with_path(state[key])
        sizes = [int(np.prod(leaf.shape)) for _, leaf in leaves]
        dtypes = sorted({str(leaf.dtype) for _, leaf in leaves})
        total += sum(sizes)
        print(
            f"  {key!r}: {sum(sizes):>8} values, {len(leaves)} leaves, dtypes {dtypes}"
        )
        for (path, leaf), size in zip(leaves, sizes):
            if size > 256:
                print(f"      {jax.tree_util.keystr(path)}: {size} {leaf.dtype}")
    print(f"  total: {total} values ({total / budget:.2f} x budget)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
