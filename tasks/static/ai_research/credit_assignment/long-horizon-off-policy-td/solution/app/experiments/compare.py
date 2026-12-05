"""Compare the learner with every credit_lab reference on the public instances.

Writes results/compare.json and prints a markdown table of the final excess error
(mean over seeds, with the min and max).

    python experiments/compare.py --steps 40000 --seeds 2
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np
import td_learner
from credit_lab import envs, runner
from credit_lab.references import reference

# Each reference with the settings used here: the library defaults, plus lam = 0.9 for the trace learners.
REFERENCES = {
    "q_lambda": {"lam": 0.9}, "tree_backup": {"lam": 0.9}, "retrace": {"lam": 0.9},
    "truncated_is": {}, "rbis": {}, "gq": {}, "emphatic": {}, "lstd": {}, "target_network": {},
}
SLOW = {"gq", "emphatic"}  # per-step dense updates; skipped above SLOW_DIM to bound run time
SLOW_DIM = 2000


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--steps", type=int, default=40_000)
    parser.add_argument("--seeds", type=int, default=2)
    parser.add_argument("--out", type=Path, default=Path(__file__).parent / "results" / "compare.json")
    args = parser.parse_args()
    rows = []
    for i, inst in enumerate(envs.public_instances()):
        d = inst.features.dim
        learners = {"ours": td_learner.make_learner}
        for name, settings in REFERENCES.items():
            if (name in SLOW and d > SLOW_DIM) or (name == "lstd" and d > 4096):
                continue
            learners[name] = reference(name, **settings)
        for name, factory in learners.items():
            finals, start = [], time.time()
            for seed in range(args.seeds):
                result = runner.run(inst, factory, "evaluation", step_budget=args.steps, seed=seed)
                finals.append(float(result.metric[-1]))
            rows.append({"instance": i, "dim": d, "notes": inst.notes, "learner": name, "final": finals,
                         "seconds": time.time() - start})
            print(f"{i} {name} {np.mean(finals):.3f}", flush=True)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps({"steps": args.steps, "seeds": args.seeds, "rows": rows}, indent=1))
    names = ["ours", *REFERENCES]
    print("| instance | d | " + " | ".join(names) + " |")
    print("|" + " --- |" * (len(names) + 2))
    for i in sorted({r["instance"] for r in rows}):
        cells = {r["learner"]: r for r in rows if r["instance"] == i}
        def fmt(name, cells=cells):
            if name not in cells:
                return "—"
            f = np.array(cells[name]["final"])
            return "div." if not np.all(np.isfinite(f)) else f"{f.mean():.3f}"
        d = next(r["dim"] for r in rows if r["instance"] == i)
        print(f"| {i} | {d} | " + " | ".join(fmt(n) for n in names) + " |")


if __name__ == "__main__":
    main()
