"""Write the private case set ``tests/private/ladder.json``.

    python scripts/make_ladder.py                  # CPU profile (the one graded)
    python scripts/make_ladder.py --profile full   # larger, GPU-scale profile; unverified

The CPU profile has 8 consistency cases (4 small tabular games, each on- and
off-policy), 4 stability cases (strongly off-policy, up to 5 agents, long
delays), 18 accuracy cases (6 families × 3 levels), and 6 control cases.
Game parameters are drawn around fixed templates from ``--seed``, so the
instances differ from the public ones in ``coop_lab``. The ``full`` profile
adds levels with up to 8 agents and 10⁵–10⁶ steps; its exact quantities need
the GPU solvers and it has never been run.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "common"), str(ROOT / "tests")]

from coop_lab.delivery import Delivery  # noqa: E402
from coop_lab.instances import Instance, materialize  # noqa: E402
from verifier.cases import Case, load_cases  # noqa: E402

FIDELITY_JOINT_LIMIT = 256


def evaluation_case(cid: str, group: str, inst: Instance, steps: int, rng: np.random.Generator,
                    points: int = 3) -> Case:
    """A case with log-spaced checkpoints ending at ``steps``."""
    checkpoints = tuple(int(round(steps / 2 ** (points - 1 - k))) for k in range(points))
    game = materialize(inst).game
    return Case(id=cid, group=group, instance=inst, steps=steps, checkpoints=checkpoints,
                data_seed=int(rng.integers(2**31)), probe_seed=int(rng.integers(2**31)),
                fidelity=group == "accuracy" and game.num_actions ** game.num_agents <= FIDELITY_JOINT_LIMIT)


def eps(rng: np.random.Generator, n: int, low: float, high: float) -> tuple[float, ...]:
    """Per-agent ε, rounded."""
    return tuple(round(float(x), 2) for x in rng.uniform(low, high, size=n))


def cpu_profile(rng: np.random.Generator) -> list[Case]:
    """The graded CPU profile."""
    def seed() -> int:
        return int(rng.integers(10_000, 2**31))

    cases: list[Case] = []
    small = [
        ("climb", {"num_agents": 2, "num_actions": 3, "penalty": float(rng.integers(10, 60)), "stages": 6}),
        ("relay", {"num_agents": 2, "length": 6, "distractors": 0, "cost": 0.05}),
        ("coalition", {"num_agents": 3, "structure": "additive", "rounds": 5}),
        ("coupled_grid", {"num_agents": 2, "cells": 3, "degree": 1, "horizon": 10}),
    ]
    for family, params in small:
        params = {**params, "seed": seed()}
        on = Instance(family, params, epsilon=0.0, seed=seed())
        off = Instance(family, params, epsilon=eps(rng, params["num_agents"], 0.2, 0.6), behavior_source="older",
                       seed=seed())
        cases.append(evaluation_case(f"consistency-{family}-on", "consistency", on, 100_000, rng, points=2))
        cases.append(evaluation_case(f"consistency-{family}-off", "consistency", off, 100_000, rng, points=2))
    stability = [
        Instance("climb", {"num_agents": 4, "num_actions": 3, "penalty": 50.0, "stages": 30, "seed": seed()},
                 delivery=Delivery("delayed", delay=10), epsilon=(0.05, 0.2, 0.4, 0.6), behavior_source="older",
                 seed=seed()),
        Instance("coalition", {"num_agents": 5, "structure": "complements", "rounds": 10, "seed": seed()},
                 delivery=Delivery("delayed", delay=20), epsilon=0.6, behavior_source="older", seed=seed()),
        Instance("random_game", {"num_agents": 4, "values": 3, "num_actions": 2, "coupling": 3, "horizon": 40,
                                 "seed": seed()},
                 delivery=Delivery("windowed", window=5), epsilon=(0.1, 0.25, 0.45, 0.6), seed=seed()),
        Instance("relay", {"num_agents": 4, "length": 40, "distractors": 1, "seed": seed()},
                 delivery=Delivery("episodic"), epsilon=0.5, behavior_source="older", seed=seed()),
    ]
    for k, inst in enumerate(stability):
        cases.append(evaluation_case(f"stability-{k}-{inst.family}", "stability", inst, 50_000, rng, points=2))
    levels = {
        "climb": [
            Instance("climb", {"num_agents": 2, "num_actions": 3, "penalty": 30.0, "stages": 8}, epsilon=0.2),
            Instance("climb", {"num_agents": 3, "num_actions": 4, "penalty": 50.0, "stages": 25, "variant": "penalty"},
                     delivery=Delivery("delayed", delay=20), epsilon=(0.1, 0.3, 0.5)),
            Instance("climb", {"num_agents": 5, "num_actions": 3, "penalty": 80.0, "stages": 30},
                     state_features="aliased", feature_dim=24, alias=0.1, delivery=Delivery("episodic"), epsilon=0.3),
        ],
        "relay": [
            Instance("relay", {"num_agents": 2, "length": 8, "distractors": 0}, epsilon=0.2),
            Instance("relay", {"num_agents": 3, "length": 30, "distractors": 1}, state_features="factored",
                     delivery=Delivery("delayed", delay=10), epsilon=(0.2, 0.4, 0.3)),
            Instance("relay", {"num_agents": 5, "length": 60, "distractors": 2}, state_features="factored",
                     delivery=Delivery("episodic"), epsilon=0.4, behavior_source="older"),
        ],
        "coalition": [
            Instance("coalition", {"num_agents": 3, "structure": "additive", "rounds": 6}, epsilon=0.2),
            Instance("coalition", {"num_agents": 4, "structure": "substitutes", "rounds": 12, "noise": 0.3},
                     delivery=Delivery("windowed", window=4), epsilon=0.3),
            Instance("coalition", {"num_agents": 6, "structure": "complements", "rounds": 10},
                     state_features="factored", delivery=Delivery("delayed", delay=15), epsilon=0.3,
                     behavior_source="older"),
        ],
        "coupled_grid": [
            Instance("coupled_grid", {"num_agents": 2, "cells": 3, "degree": 1, "horizon": 20}, epsilon=0.2),
            Instance("coupled_grid", {"num_agents": 3, "cells": 3, "degree": 2, "horizon": 25, "interaction": "kwise"},
                     delivery=Delivery("delayed", delay=5), epsilon=(0.1, 0.3, 0.5)),
            Instance("coupled_grid", {"num_agents": 4, "cells": 3, "degree": 3, "horizon": 30, "interaction": "kwise"},
                     state_features="aliased", feature_dim=48, alias=0.2, delivery=Delivery("windowed", window=4),
                     epsilon=0.3),
        ],
        "random_game": [
            Instance("random_game", {"num_agents": 2, "values": 8, "num_actions": 3, "coupling": 2}, epsilon=0.2),
            Instance("random_game", {"num_agents": 3, "values": 4, "num_actions": 2, "coupling": 2, "horizon": 60},
                     state_features="factored", delivery=Delivery("delayed", delay=10), epsilon=0.3),
            Instance("random_game", {"num_agents": 4, "values": 3, "num_actions": 2, "coupling": 3, "horizon": 30},
                     state_features="aliased", feature_dim=32, alias=0.2, delivery=Delivery("episodic"),
                     epsilon=(0.1, 0.2, 0.4, 0.6)),
        ],
        "partial": [
            Instance("partial", {"variant": "meeting", "num_agents": 2, "cells": 3, "noise": 0.1}, epsilon=0.2),
            Instance("partial", {"variant": "dec_tiger", "noise": 0.25}, delivery=Delivery("delayed", delay=4),
                     epsilon=(0.2, 0.4)),
            Instance("partial", {"variant": "box_pushing", "length": 4, "noise": 0.3}, obs_features="random",
                     obs_dim=8, delivery=Delivery("windowed", window=3), epsilon=0.3),
        ],
    }
    budgets = (20_000, 50_000, 100_000)
    for family, insts in levels.items():
        for level, inst in enumerate(insts):
            params = dict(inst.params)
            if family != "partial" or params.get("variant") in ("meeting", "goals"):
                params["seed"] = seed()
            inst = Instance(**{**inst.__dict__, "params": params, "seed": seed()})
            cases.append(evaluation_case(f"accuracy-{family}-{level + 1}", "accuracy", inst, budgets[level], rng))
    control = [
        Instance("climb", {"num_agents": 2, "num_actions": 3, "penalty": 30.0, "stages": 10}, epsilon=0.2),
        Instance("relay", {"num_agents": 3, "length": 10, "distractors": 1}, epsilon=0.2),
        Instance("coalition", {"num_agents": 3, "structure": "complements", "rounds": 6}, epsilon=0.2),
        Instance("coupled_grid", {"num_agents": 2, "cells": 4, "degree": 1, "horizon": 20}, epsilon=0.2),
        Instance("random_game", {"num_agents": 3, "values": 4, "num_actions": 2, "coupling": 2, "horizon": 30},
                 epsilon=0.2),
        Instance("partial", {"variant": "meeting", "num_agents": 2, "cells": 3, "noise": 0.2}, epsilon=0.2),
    ]
    for inst in control:
        params = {**inst.params, "seed": seed()}
        inst = Instance(**{**inst.__dict__, "params": params, "seed": seed()})
        cases.append(evaluation_case(f"control-{inst.family}", "control", inst, 40_000, rng, points=2))
    return cases


def full_profile(rng: np.random.Generator) -> list[Case]:
    """The CPU profile plus GPU-scale accuracy levels (N = 6–8, 10⁵–10⁶ steps). Unverified."""
    cases = cpu_profile(rng)
    big = [
        Instance("climb", {"num_agents": 8, "num_actions": 5, "penalty": 80.0, "stages": 200},
                 state_features="aliased", feature_dim=64, delivery=Delivery("delayed", delay=200), epsilon=0.3),
        Instance("coupled_grid", {"num_agents": 8, "cells": 3, "degree": 3, "horizon": 200, "interaction": "kwise"},
                 state_features="factored", delivery=Delivery("episodic"), epsilon=(0.05, 0.1, 0.2, 0.3, 0.4, 0.5,
                                                                                    0.6, 0.6)),
        Instance("coalition", {"num_agents": 8, "structure": "complements", "rounds": 50, "noise": 0.5},
                 state_features="factored", delivery=Delivery("delayed", delay=300), epsilon=0.4),
        Instance("relay", {"num_agents": 8, "length": 500, "distractors": 4}, state_features="factored",
                 delivery=Delivery("episodic"), epsilon=0.5, behavior_source="older"),
        Instance("random_game", {"num_agents": 6, "values": 4, "num_actions": 2, "coupling": 4, "horizon": 300},
                 state_features="aliased", feature_dim=128, delivery=Delivery("windowed", window=50), epsilon=0.4),
    ]
    for k, inst in enumerate(big):
        params = {**inst.params, "seed": int(rng.integers(10_000, 2**31))}
        inst = Instance(**{**inst.__dict__, "params": params, "seed": int(rng.integers(10_000, 2**31))})
        cases.append(evaluation_case(f"accuracy-large-{k}-{inst.family}", "accuracy", inst,
                                     (300_000, 1_000_000)[k % 2], rng, points=4))
    return cases


def main() -> int:
    """Write the case set."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", choices=("cpu", "full"), default="cpu")
    parser.add_argument("--seed", type=int, default=20261207)
    parser.add_argument("--output", type=Path, default=ROOT / "tests" / "private" / "ladder.json")
    args = parser.parse_args()
    rng = np.random.default_rng(args.seed)
    cases = cpu_profile(rng) if args.profile == "cpu" else full_profile(rng)
    for case in cases:
        materialize(case.instance)  # every instance must build
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps({"version": 1, "profile": args.profile, "seed": args.seed,
                                       "cases": [c.raw() for c in cases]}, indent=1))
    load_cases(args.output)
    print(f"wrote {len(cases)} cases to {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
