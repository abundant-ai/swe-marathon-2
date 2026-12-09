"""Compile one learner for one task shape and write its programs to a directory.

Usage: ``python export_job.py < job.json`` where the job has the fields
``learner``, ``paths``, ``observation_shape``, ``action``, ``total_steps``,
``out`` and optionally ``blocked`` (module names the learner may not import). Used by the runner to build learners in a separate process.
"""

from __future__ import annotations

import importlib
import json
import os
import sys
from pathlib import Path


def main() -> int:
    """Read a job from standard input, export the learner, and write three files.

    Returns:
        Zero on success. Any exception propagates and gives a non-zero exit.
    """
    job = json.load(sys.stdin)
    sys.path[:0] = job["paths"]
    os.environ.setdefault("JAX_PLATFORMS", "cpu")

    import numpy as np

    from runner.budget import param_budget
    from runner.compiled import export_learner
    from runner.specs import ActionSpec, ObservationSpec, RunConfig

    obs = ObservationSpec(tuple(job["observation_shape"]))
    action = job["action"]
    if action["kind"] == "discrete":
        act = ActionSpec(kind="discrete", num_actions=int(action["num_actions"]))
    else:
        act = ActionSpec(
            kind="continuous",
            shape=tuple(action["shape"]),
            low=np.asarray(action["low"], np.float32),
            high=np.asarray(action["high"], np.float32),
        )
    for name in job.get("blocked", ()):
        sys.modules[name] = None  # type: ignore[assignment]  # makes ``import name`` fail
    module = importlib.import_module(job["learner"])
    learner = module.make_learner(
        obs, act, RunConfig(param_budget(obs, act), int(job["total_steps"]))
    )
    out = Path(job["out"])
    for name, blob in export_learner(learner, obs, act).items():
        (out / f"{name}.bin").write_bytes(blob)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
