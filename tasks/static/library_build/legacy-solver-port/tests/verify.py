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
        "8,6,1,4,4,4,6,7,1,5",
        "--expected-hidden",
        "45,32,6,82,44,44,48,42,9,49",
        "--time-budget",
        "34000",
    ]
)
