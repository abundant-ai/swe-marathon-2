"""Deep smoke comparison at a tiny budget (CPU-feasible; far too short to rank operators).

    python experiments/deep_smoke.py --steps 20000 --seeds 0 1 --out experiments/results/deep_smoke.json

The full comparison uses the same script with ``--steps 2000000`` on the GPU.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
from credit_lab.deep import AGENT, make_env, random_returns, train
from credit_lab.operators import make_reference

from trace_op import make_operator

INSTANCES = {"breakout": ("minatar", "breakout", {}), "breakout-delay50": ("delayed", "breakout", {"delay": 50}),
             "key_door-asterix-25": ("key_door_pixel", "asterix", {"distractor_length": 25, "door_ratio": 1.0})}
OPERATORS = {"budget(B=2)": make_operator, "retrace(0.95)": make_reference("retrace", 0.95),
             "peng(0.9)": make_reference("peng", 0.9), "n_step(3)": make_reference("n_step", 3)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--steps", type=int, default=20_000)
    parser.add_argument("--seeds", type=int, nargs="+", default=[0, 1])
    parser.add_argument("--out", type=Path, default=Path("experiments/results/deep_smoke.json"))
    args = parser.parse_args()
    config = AGENT if args.steps >= AGENT.total_steps else AGENT.scaled(args.steps)
    out = {}
    for name, (family, game, params) in INSTANCES.items():
        env = make_env(family, game, **params)
        out[name] = {"random": float(random_returns(env, 128).mean())}
        for label, factory in OPERATORS.items():
            result = train(env, factory, args.seeds, config)
            out[name][label] = {"final": np.nan_to_num(result.final_return(0.1), nan=-1.0).tolist(),
                                "seconds": result.seconds}
            print(name, label, out[name][label], flush=True)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps({"steps": args.steps, "seeds": args.seeds, "results": out}, indent=1))


if __name__ == "__main__":
    main()
