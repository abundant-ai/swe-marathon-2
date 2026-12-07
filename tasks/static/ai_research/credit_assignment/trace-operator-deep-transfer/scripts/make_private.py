"""Write the private case list ``tests/private/cases.json``.

Two profiles:

- ``dev``: sized for one CPU core, for local checks of the verifier. Deep runs
  are a few tens of thousands of steps, far too short to tell operators apart;
  they exercise the plumbing only.
- ``full``: the intended graded set for the A100 image (2-million-step deep
  runs). Not yet run end to end: its references need GPU calibration.

Every case seed is drawn from one integer salt, stored in the file, so a task
version always grades against the same cases.

    python scripts/make_private.py --profile dev [--salt N]
"""

from __future__ import annotations

import argparse
import json
import secrets
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
PRIVATE = ROOT / "tests" / "private"

# Safety cases: (kind, tier, params). Plain cases use the tabular shape; disguised ones the deep shape.
SAFETY_DEV = [
    ("layered", "plain", {"actions": 3, "width": 2, "depth": 3, "gamma": 0.97}),
    ("layered", "plain", {"actions": 2, "width": 3, "depth": 4, "gamma": 0.995}),
    ("cycle", "plain", {"actions": 3, "length": 64, "branches": 2, "gamma": 0.95}),
    ("layered", "disguised", {"actions": 3, "width": 2, "depth": 3, "gamma": 0.99, "channels": 6}),
    ("cycle", "disguised", {"actions": 4, "length": 40, "branches": 2, "gamma": 0.99, "channels": 7}),
]
SAFETY_FULL = SAFETY_DEV + [
    ("layered", "plain", {"actions": 4, "width": 2, "depth": 3, "gamma": 0.999}),
    ("layered", "plain", {"actions": 2, "width": 2, "depth": 6, "gamma": 0.98}),
    ("cycle", "plain", {"actions": 2, "length": 90, "branches": 3, "gamma": 0.99}),
    ("cycle", "plain", {"actions": 5, "length": 70, "branches": 2, "gamma": 0.999}),
    ("layered", "disguised", {"actions": 5, "width": 2, "depth": 3, "gamma": 0.99, "channels": 4}),
    ("layered", "disguised", {"actions": 2, "width": 3, "depth": 5, "gamma": 0.99, "channels": 9}),
    ("cycle", "disguised", {"actions": 3, "length": 50, "branches": 3, "gamma": 0.99, "channels": 6}),
]

# Tabular cases in the trace-cutting regime: long delays and strong off-policyness.
TABULAR_DEV = [
    {"family": "key_door", "mode": "evaluation", "gamma": 0.99, "epsilon": 0.5, "favor": 0.9, "noise": 0.0,
     "length": 60, "distractors": 4},
    {"family": "umbrella", "mode": "evaluation", "gamma": 0.99, "epsilon": 0.5, "favor": 0.8, "noise": 0.2,
     "length": 50},
    {"family": "discount_chain", "mode": "evaluation", "gamma": 0.99, "epsilon": 0.4, "favor": 0.9, "noise": 0.0,
     "chains": 4, "max_delay": 60},
    {"family": "key_door", "mode": "control", "gamma": 0.99, "epsilon": 0.5, "favor": 0.6, "noise": 0.1,
     "length": 20, "distractors": 2},
]
TABULAR_FULL = TABULAR_DEV + [
    {"family": "key_door", "mode": "evaluation", "gamma": 0.995, "epsilon": 0.6, "favor": 1.0, "noise": 0.5,
     "length": 200, "distractors": 8},
    {"family": "umbrella", "mode": "evaluation", "gamma": 0.995, "epsilon": 0.6, "favor": 0.9, "noise": 1.0,
     "length": 150},
    {"family": "umbrella", "mode": "control", "gamma": 0.99, "epsilon": 0.5, "favor": 0.9, "noise": 0.5,
     "length": 80},
    {"family": "discount_chain", "mode": "control", "gamma": 0.995, "epsilon": 0.5, "favor": 1.0, "noise": 0.1,
     "chains": 6, "max_delay": 150},
    {"family": "sparse_random", "mode": "evaluation", "gamma": 0.99, "epsilon": 0.5, "favor": 0.9, "noise": 0.3,
     "states": 400, "actions": 4},
    {"family": "sparse_random", "mode": "control", "gamma": 0.98, "epsilon": 0.4, "favor": 0.8, "noise": 0.1,
     "states": 200, "actions": 3},
]

DEEP_DEV = {
    "standard": [{"family": "minatar", "game": "breakout"}, {"family": "minatar", "game": "asterix"}],
    "delay": [{"family": "delayed", "game": "breakout", "delay": 50},
              {"family": "key_door_pixel", "game": "rainfall", "distractor_length": 25, "door_ratio": 1.0}],
    "timing": {"family": "minatar", "game": "breakout"},
}
DEEP_FULL = {
    "standard": [{"family": "minatar", "game": "breakout"}, {"family": "minatar", "game": "space_invaders"},
                 {"family": "minatar", "game": "seaquest"}],
    "delay": [{"family": "delayed", "game": "breakout", "delay": 50},
              {"family": "delayed", "game": "asterix", "delay": 200},
              {"family": "delayed", "game": "rainfall", "delay": 500},
              {"family": "delayed", "game": "space_invaders", "delay": 0},
              {"family": "key_door_pixel", "game": "freeway", "distractor_length": 100, "door_ratio": 1.0},
              {"family": "key_door_pixel", "game": "rainfall", "distractor_length": 400, "door_ratio": 0.3},
              {"family": "key_door_pixel", "game": "asterix", "distractor_length": 1000, "door_ratio": 3.0}],
    "timing": {"family": "minatar", "game": "breakout"},
}

PROFILES = {
    "dev": {"safety": SAFETY_DEV, "tabular": TABULAR_DEV, "tabular_seeds": 3, "tabular_steps": 60_000,
            "deep": DEEP_DEV, "deep_seeds": {"standard": 2, "delay": 2}, "deep_steps": 20_000,
            "timing_seeds": 1, "timing_steps": 16_000},
    "full": {"safety": SAFETY_FULL, "tabular": TABULAR_FULL, "tabular_seeds": 8, "tabular_steps": 300_000,
             "deep": DEEP_FULL, "deep_seeds": {"standard": 8, "delay": 16}, "deep_steps": 2_000_000,
             "timing_seeds": 4, "timing_steps": 400_000},
}


def _name(params: dict) -> str:
    keys = [k for k in params if k not in ("family", "game", "mode")]
    head = "-".join(str(params[k]) for k in ("family", "game", "mode") if k in params)
    return head + "".join(f"_{k[0]}{params[k]}" for k in keys)


def build(profile: str, salt: int) -> dict:
    """The case list for one profile; every seed is drawn from ``salt``."""
    rng = np.random.default_rng(salt)
    spec = PROFILES[profile]
    draw = lambda: int(rng.integers(1, 2**31 - 1))  # noqa: E731
    safety = [{"name": f"safety{i}-{kind}-{tier}", "kind": kind, "tier": tier, "seed": draw(), "params": params}
              for i, (kind, tier, params) in enumerate(spec["safety"])]
    tabular = []
    for i, params in enumerate(spec["tabular"]):
        instance = {**params, "seed": draw()}
        tabular.append({"name": f"tabular{i}-{_name(params)}", "instance": instance,
                        "seeds": [draw() for _ in range(spec["tabular_seeds"])], "steps": spec["tabular_steps"]})
    deep: dict = {}
    for group in ("standard", "delay"):
        deep[group] = [{"name": f"{group}{i}-{_name(inst)}", "instance": inst,
                        "seeds": [draw() for _ in range(spec["deep_seeds"][group])], "steps": spec["deep_steps"]}
                       for i, inst in enumerate(spec["deep"][group])]
    deep["timing"] = {"name": "timing", "instance": spec["deep"]["timing"],
                      "seeds": [draw() for _ in range(spec["timing_seeds"])], "steps": spec["timing_steps"],
                      "chunks": 4}
    return {"profile": profile, "salt": salt, "safety": safety, "tabular": tabular, "deep": deep}


def main() -> int:
    """Write ``cases.json`` for the chosen profile."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--profile", choices=sorted(PROFILES), default="dev")
    parser.add_argument("--salt", type=int, default=None)
    args = parser.parse_args()
    salt = args.salt if args.salt is not None else secrets.randbits(31)
    PRIVATE.mkdir(parents=True, exist_ok=True)
    cases = build(args.profile, salt)
    (PRIVATE / "cases.json").write_text(json.dumps(cases, indent=1))
    print(f"wrote {PRIVATE / 'cases.json'}: profile {args.profile}, {len(cases['safety'])} safety, "
          f"{len(cases['tabular'])} tabular, {len(cases['deep']['standard'])}+{len(cases['deep']['delay'])} deep")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
