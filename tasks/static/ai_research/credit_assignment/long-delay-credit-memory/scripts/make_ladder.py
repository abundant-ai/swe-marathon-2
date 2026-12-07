"""Write ``tests/private/ladder.json``: the private instance set.

Rows hold one instance per rung, where the rung is the instance's credit
length (100, 250, 500, 1000, 2000). C rows isolate credit assignment, J rows
need memory and credit together. Easy instances are short memory-only
T-mazes; hard instances are the stress variants plus one held-out family.
Every instance's encoding is drawn from the stored salt, so a fresh salt
gives new encodings of the same tasks.

    python scripts/make_ladder.py              # new random salt
    python scripts/make_ladder.py --salt 7     # fixed salt (local checks)
"""

from __future__ import annotations

import argparse
import json
import secrets
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNGS = (100, 250, 500, 1000, 2000)


def tmaze(memory: int, credit: int, marked: bool, sigma: float) -> dict:
    return {"family": "delayed_tmaze", "params": {"memory": memory, "credit": credit, "marked_arms": marked,
                                                  "sigma": sigma}}


def build(salt: int) -> dict:
    instances: dict[str, dict] = {}
    rows = []

    def row(name: str, group: str, label: str, make) -> None:
        rungs = {}
        for c in RUNGS:
            instance_id = f"{name}-c{c}"
            instances[instance_id] = make(c) | {"group": group, "row": name}
            rungs[str(c)] = instance_id
        rows.append({"name": name, "group": group, "label": label, "rungs": rungs})

    row("C1", "C", "delayed T-maze, marked arms, distractor sigma 0.5", lambda c: tmaze(5, c, True, 0.5))
    row("C2", "C", "delayed T-maze, marked arms, distractor sigma 1", lambda c: tmaze(5, c, True, 1.0))
    row("C3", "C", "key-to-door, inventory shown, distractor scale 1",
        lambda c: {"family": "key_door", "params": {"distractor": c - 2, "scale": 1.0, "visible_inventory": True}})
    row("C4", "C", "causal switch credit twin, 4 switches, sigma 1",
        lambda c: {"family": "causal_switch", "params": {"switches": 4, "delay_min": c - 1, "delay_max": c - 1,
                                                         "sigma": 1.0, "payments": 1, "causal": 2,
                                                         "twin_kind": "credit"}})
    row("J1", "J", "delayed T-maze, unmarked arms, memory 250, sigma 0.5", lambda c: tmaze(250, c, False, 0.5))
    row("J2", "J", "delayed T-maze, unmarked arms, memory 1000, sigma 0.5", lambda c: tmaze(1000, c, False, 0.5))
    row("J3", "J", "key-to-door, inventory not shown, distractor scale 1",
        lambda c: {"family": "key_door", "params": {"distractor": c - 2, "scale": 1.0, "visible_inventory": False}})

    easy = []
    for kind in ("passive_tmaze", "active_tmaze"):
        for n in (10, 50, 100):
            instance_id = f"A-{kind}-L{n}"
            params = {"length": n} if kind == "passive_tmaze" else {"length": n, "shaping": True}
            instances[instance_id] = {"family": kind, "params": params, "group": "A"}
            easy.append(instance_id)

    hard_specs = {
        "X-switch-jitter": ({"family": "causal_switch", "params": {"switches": 4, "delay_min": 1000,
                                                                   "delay_max": 1999, "sigma": 1.0, "payments": 1,
                                                                   "causal": 1}},
                            "causal switch, 4 switches, delay 1000 to 1999"),
        "X-switch-k8": ({"family": "causal_switch", "params": {"switches": 8, "delay_min": 1999, "delay_max": 1999,
                                                               "sigma": 2.0, "payments": 1, "causal": 6}},
                        "causal switch, 8 switches, delay 1999, sigma 2"),
        "X-switch-split": ({"family": "causal_switch", "params": {"switches": 4, "delay_min": 1999,
                                                                  "delay_max": 1999, "sigma": 1.0, "payments": 4,
                                                                  "causal": 0}},
                           "causal switch, payoff split into 4 payments"),
        "X-keydoor-scale2": ({"family": "key_door", "params": {"distractor": 1998, "scale": 2.0,
                                                               "visible_inventory": False}},
                             "key-to-door, inventory not shown, distractor scale 2, 1998 steps"),
        "X-active-L1500": ({"family": "active_tmaze", "params": {"length": 1500, "shaping": True}},
                           "active T-maze, length 1500"),
        "X-cued-lever": ({"family": "cued_lever", "params": {"levers": 3, "prephase": 500, "delay": 999,
                                                             "sigma": 1.0, "cue_steps": 1}},
                         "a task shape not in the public library: cue, blank phase, 3-way lever, delayed payoff"),
    }
    hard = []
    for instance_id, (spec, label) in hard_specs.items():
        instances[instance_id] = spec | {"group": "X", "label": label}
        hard.append(instance_id)

    instances["G-determinism"] = tmaze(5, 100, True, 1.0) | {"group": "gate"}
    return {"salt": salt, "instances": instances, "rows": rows, "easy": easy, "hard": hard,
            "determinism": "G-determinism"}


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--salt", type=int, default=None)
    p.add_argument("--output", type=Path, default=ROOT / "tests" / "private" / "ladder.json")
    args = p.parse_args()
    data = build(secrets.randbelow(2**31) if args.salt is None else args.salt)
    sys.path[:0] = [str(ROOT / "common"), str(ROOT / "tests")]
    from verifier.ladder import load  # check that every instance builds and its exact quantities hold
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(data, indent=1) + "\n")
    ladder = load(args.output)
    for instance_id in data["instances"]:
        inst = ladder.instance(instance_id)
        q = inst.exact()
        print(f"{instance_id:24s} memory {q.memory_length:5d} credit {q.credit_length:5d} "
              f"max_steps {inst.max_episode_steps:5d}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
