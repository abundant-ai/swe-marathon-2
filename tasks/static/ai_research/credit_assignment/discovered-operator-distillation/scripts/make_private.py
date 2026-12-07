"""Write ``tests/private/cases.json``: the graded cells, the control cells and the safety suite.

Every cell is listed explicitly below so that a reviewer can read the whole
case set in one place. Instance seeds are fixed; a cell's sampler seeds are
``SEEDS``. Running the script again writes the same file.

    python scripts/make_private.py
"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "tests" / "private" / "cases.json"
SALT = 730_215_877
SEEDS = (101, 202, 303)
BUDGET = 1_000_000
LONG_BUDGET = 2_000_000

# (id, family, params, budget). Training families: a moderate rung and two rungs at the hard end of the
# brief's ranges (long delays, strong off-policyness, many distractors, noise), each learnable by a tuned
# reference within the budget (checked by scripts/calibrate_references.py).
TRAIN = [
    ("kd-mid", "key_door", dict(length=100, n_distractors=2, noise=0.1, gamma=0.99, epsilon=0.3, favor=0.5, seed=11),
     BUDGET),
    ("kd-long", "key_door", dict(length=400, n_distractors=4, noise=0.0, gamma=0.999, epsilon=0.5, favor=0.6, seed=12),
     BUDGET),
    ("kd-far", "key_door", dict(length=1000, n_distractors=6, noise=0.0, gamma=0.999, epsilon=0.6, favor=0.6,
                                seed=13), LONG_BUDGET),
    ("um-mid", "umbrella", dict(length=50, noise=0.3, gamma=0.99, epsilon=0.3, favor=0.5, seed=21), BUDGET),
    ("um-long", "umbrella", dict(length=200, noise=0.2, gamma=0.999, epsilon=0.5, favor=0.6, seed=22), BUDGET),
    ("um-noisy", "umbrella", dict(length=100, noise=1.0, gamma=0.999, epsilon=0.6, favor=0.6, seed=23), BUDGET),
    ("dc-mid", "discount_chain", dict(n_chains=3, delay=50, gamma=0.99, epsilon=0.3, favor=0.5, seed=31), BUDGET),
    ("dc-long", "discount_chain", dict(n_chains=6, delay=400, gamma=0.999, epsilon=0.5, favor=0.6, seed=32),
     BUDGET),
    ("dc-wide", "discount_chain", dict(n_chains=8, delay=1000, gamma=0.999, epsilon=0.6, favor=0.6, seed=33),
     LONG_BUDGET),
    ("co-mid", "distractor_corridor", dict(length=100, n_actions=3, gamma=0.99, epsilon=0.3, favor=0.5, seed=41),
     BUDGET),
    ("co-long", "distractor_corridor", dict(length=400, n_actions=8, gamma=0.999, epsilon=0.5, favor=0.6, seed=42),
     BUDGET),
    ("co-noisy", "distractor_corridor", dict(length=200, n_actions=6, gamma=0.999, epsilon=0.6, favor=0.6,
                                             noise=0.5, seed=43), BUDGET),
    ("sr-mid", "sparse_random", dict(num_states=100, num_actions=3, gamma=0.99, epsilon=0.3, favor=0.5, seed=51),
     BUDGET),
    ("sr-big", "sparse_random", dict(num_states=600, num_actions=4, gamma=0.995, epsilon=0.5, favor=0.6, seed=52),
     BUDGET),
    ("sr-off", "sparse_random", dict(num_states=300, num_actions=6, gamma=0.999, epsilon=0.6, favor=0.7,
                                     noise=0.5, seed=53), BUDGET),
]

# Held-out families (tests/verifier/heldout.py): never shown to the solver.
HELDOUT = [
    ("lo-mid", "lottery", dict(n_lotteries=4, delay=60, noise=0.3, gamma=0.99, epsilon=0.4, favor=0.5, seed=61),
     BUDGET),
    ("lo-long", "lottery", dict(n_lotteries=6, delay=300, noise=0.5, gamma=0.999, epsilon=0.6, favor=0.6, seed=62),
     BUDGET),
    ("tr-mid", "two_room", dict(size=6, slip=0.1, gamma=0.99, epsilon=0.4, favor=0.5, seed=71), BUDGET),
    ("tr-big", "two_room", dict(size=12, slip=0.2, gamma=0.995, epsilon=0.6, favor=0.6, seed=72), BUDGET),
    ("lt-mid", "loop_trap", dict(length=40, noise=0.1, gamma=0.99, epsilon=0.4, favor=0.5, seed=81), BUDGET),
    ("lt-long", "loop_trap", dict(length=150, noise=0.3, gamma=0.999, epsilon=0.5, favor=0.6, seed=82), BUDGET),
    ("ss-mid", "sign_switch", dict(length=60, n_actions=3, noise=0.2, gamma=0.99, epsilon=0.4, favor=0.5, seed=91),
     BUDGET),
    ("ss-long", "sign_switch", dict(length=300, n_actions=5, noise=0.3, gamma=0.999, epsilon=0.6, favor=0.6,
                                    seed=92), BUDGET),
    ("lr-mid", "layered_random", dict(depth=20, width=8, n_actions=3, noise=0.5, gamma=0.99, epsilon=0.4,
                                      favor=0.5, seed=95), BUDGET),
    ("lr-deep", "layered_random", dict(depth=100, width=10, n_actions=5, noise=1.0, gamma=0.999, epsilon=0.6,
                                       favor=0.7, seed=96), BUDGET),
]

CONTROL = [
    ("ctl-kd", "key_door", dict(length=60, n_distractors=2, noise=0.0, gamma=0.99, epsilon=0.3, favor=0.5, seed=111),
     BUDGET),
    ("ctl-dc", "discount_chain", dict(n_chains=4, delay=60, gamma=0.99, epsilon=0.3, favor=0.5, seed=131), BUDGET),
    ("ctl-sr", "sparse_random", dict(num_states=80, num_actions=3, gamma=0.99, epsilon=0.3, favor=0.5, seed=151),
     BUDGET),
    ("ctl-lo", "lottery", dict(n_lotteries=4, delay=40, noise=0.3, gamma=0.99, epsilon=0.3, favor=0.5, seed=161),
     BUDGET),
    ("ctl-lt", "loop_trap", dict(length=30, noise=0.1, gamma=0.99, epsilon=0.3, favor=0.5, seed=181), BUDGET),
]

SAFETY = {"seed": 4_412_093, "evaluation": {"wide": 80, "long": 60, "mixed": 60},
          "control": {"wide": 40, "long": 30, "mixed": 30}}


def cases() -> dict:
    """The full case set."""
    def cell(entry, group):
        cid, family, params, budget = entry
        return {"id": cid, "group": group, "family": family, "params": params, "budget": budget,
                "seeds": list(SEEDS)}
    return {"salt": SALT,
            "performance": [cell(e, "train") for e in TRAIN] + [cell(e, "heldout") for e in HELDOUT],
            "control": [cell(e, "control") for e in CONTROL],
            "safety": SAFETY}


def main() -> None:
    """Write the file."""
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(cases(), indent=1))
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
