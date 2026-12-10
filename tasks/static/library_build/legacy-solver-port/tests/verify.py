"""Harbor entry point: scores the solver written in the agent container (artifact /workspace/solver) on all ten areas.

The reward is the fraction of the ten areas in which every hidden case and every example (visible case) passes (an area
counts only when all its jobs are right); the per-area mean (each area score is the fraction of its hidden cases that pass) is kept as score_raw.
"""

import sys

sys.path.insert(0, "/tests")
import verify_core

verify_core.main(
    [
        "--step",
        "10",
        "--solver",
        "/workspace/solver",
        "--refs",
        "/tests/private",
        "--out",
        "/logs/verifier/reward.json",
        "--reward-mode",
        "area",
        "--expected-visible",
        "1,1,1,1,1,1,1,1,1,1",
        "--expected-hidden",
        "63,51,9,116,57,58,80,57,10,61",
        "--time-budget",
        "34000",
    ]
)
