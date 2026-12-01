"""Harbor entry point: scores the solver written in the agent container (artifact /workspace/solver) on all six areas.

The reward is the mean of the six per-area scores; each area score is the fraction of its hidden cases that pass.
"""

import sys

sys.path.insert(0, "/tests")
import verify_core

verify_core.main(
    [
        "--step",
        "6",
        "--solver",
        "/workspace/solver",
        "--refs",
        "/tests/private",
        "--out",
        "/logs/verifier/reward.json",
        "--reward-mode",
        "mean",
    ]
)
