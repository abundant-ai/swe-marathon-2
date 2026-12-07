"""Credit and value errors of the model-based learner and the references on public instances.

    python experiments/compare.py --out experiments/results/compare.json
    python experiments/compare.py --instances relay-long --learners oracle,tree_backup --seeds 3

Each (instance, learner, seed) trains on fresh behavior data and is measured on the same probe windows
(seed 0) at every checkpoint. Learners run one after another on one core. ``oracle`` is this package;
``oracle:no_prior`` and ``oracle:mean_fallback`` are its ablations (see the paper).
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np

from coop_lab.instances import public_instance
from coop_lab.references import REFERENCES, make_reference
from coop_lab.runner import make_probes, run_evaluation

DEFAULT_INSTANCES = ("relay-short", "climb-penalty-delayed", "coalition-complements", "coalition-null-older",
                     "grid-pairs", "random-small", "partial-tiger", "relay-long")


def build(name: str, spec):
    """A learner by name, with ablations applied by setting module constants for this learner only."""
    if name.startswith("oracle"):
        import team_credit.model as model
        import team_credit.planning as planning
        from team_credit import make_learner
        model.PAIR_SCALE = 1000.0 if name == "oracle:no_prior" else 0.3
        planning.FALLBACK_SCALE = 0.0 if name == "oracle:mean_fallback" else 1.0
        return make_learner(spec, "evaluation")
    return make_reference(name, spec, "evaluation")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--instances", default=",".join(DEFAULT_INSTANCES))
    parser.add_argument("--learners", default="oracle,oracle:no_prior,oracle:mean_fallback," + ",".join(REFERENCES))
    parser.add_argument("--steps", type=int, default=20_000)
    parser.add_argument("--seeds", type=int, default=3)
    parser.add_argument("--out", type=Path, default=Path("experiments/results/compare.json"))
    args = parser.parse_args()
    checkpoints = tuple(int(args.steps / 2 ** k) for k in (3, 2, 1, 0))
    records = []
    for inst_name in args.instances.split(","):
        inst = public_instance(inst_name)
        probes = make_probes(inst, seed=0)
        for learner in args.learners.split(","):
            for seed in range(1, args.seeds + 1):
                start = time.process_time()
                try:
                    curve = run_evaluation(build(learner, inst.spec), inst, args.steps, checkpoints, probes, seed)
                except (ValueError, MemoryError) as exc:  # a reference that refuses the instance
                    records.append({"instance": inst_name, "learner": learner, "seed": seed, "error": str(exc)})
                    continue
                records.append({"instance": inst_name, "learner": learner, "seed": seed, "curve": curve,
                                "cpu_seconds": round(time.process_time() - start, 2)})
                last = curve[-1]
                print(f"{inst_name:24s} {learner:22s} seed {seed}: shapley {last['shapley_error']:.3g} "
                      f"counterfactual {last['counterfactual_error']:.3g} value {last['value_error']:.3g}", flush=True)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps({"steps": args.steps, "checkpoints": checkpoints, "records": records}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
