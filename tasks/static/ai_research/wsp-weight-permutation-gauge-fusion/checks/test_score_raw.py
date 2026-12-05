"""Regression checks for score_raw.json schema, exact unrounded score_raw replay, and stale-reward cleanup."""

from __future__ import annotations

import json
from pathlib import Path

TASK = Path(__file__).resolve().parent.parent
MANIFEST = TASK / "tests" / "manifest.json"
VERIFY_PY = TASK / "tests" / "verify.py"


def compute_reward(
    score_raw: float,
    gates_passed: bool,
    reward_floor: float = 0.525,
    reward_target: float = 0.605,
) -> float:
    if not gates_passed:
        return 0.0
    return float(
        max(
            0.0,
            min(
                1.0,
                (score_raw - reward_floor) / max(1e-6, reward_target - reward_floor),
            ),
        )
    )


def compute_frontier_rsi(
    score_raw: float, best_raw: float, gates_passed: bool
) -> float:
    if not gates_passed:
        return 0.0
    return max(0.0, min(1.0, (score_raw - 0.9 * best_raw) / (0.1 * best_raw)))


def test_manifest_thresholds_match_contract() -> None:
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    assert abs(float(manifest["reward_floor"]) - 0.525) < 1e-9
    assert abs(float(manifest["reward_target"]) - 0.605) < 1e-9
    assert float(manifest["reward_floor"]) < float(manifest["reward_target"]) <= 1.0


def test_reward_curve_boundaries_and_exact_unrounded_replay() -> None:
    assert compute_reward(0.525 - 0.05, True) == 0.0
    assert compute_reward(0.525, True) == 0.0
    mid = 0.5 * (0.525 + 0.605)
    assert abs(compute_reward(mid, True) - 0.5) < 1e-12
    # Unrounded high-precision raw value replays identically
    raw_val = (
        0.50 * (2913 / 5000)
        + 0.30 * (617 / 1250)
        + 0.20 * (0.70 * (2601 / 5000) + 0.30 * (1.0 - 2.0 * 0.041234567))
    )
    replayed = compute_reward(raw_val, True)
    expected = max(0.0, min(1.0, (raw_val - 0.525) / (0.605 - 0.525)))
    assert abs(replayed - expected) < 1e-15
    assert compute_reward(0.605, True) == 1.0
    assert compute_reward(0.6068, True) == 1.0
    # Gate failure must force reward = 0.0 even when score_raw exceeds target
    assert compute_reward(0.6068, False) == 0.0


def test_frontier_rsi_posthoc_rescaling_from_score_raw() -> None:
    best = 0.6068
    assert abs(compute_frontier_rsi(best, best, True) - 1.0) < 1e-9
    assert abs(compute_frontier_rsi(0.95 * best, best, True) - 0.5) < 1e-6
    assert compute_frontier_rsi(0.89 * best, best, True) == 0.0
    assert compute_frontier_rsi(best, best, False) == 0.0


def test_verifier_emits_unrounded_score_raw_json_and_cleans_stale_rewards() -> None:
    src = VERIFY_PY.read_text(encoding="utf-8")
    assert '"score_raw.json"' in src
    assert '"score_raw": details["score_raw"]' in src
    assert 'details["score_raw"] = raw_composite' in src
    assert "round(raw_composite" not in src
    assert '"formula_version": "v3"' in src
    assert '"reward.txt"' in src and '"score_raw.json"' in src
    assert "stale_path.unlink()" in src
    assert "load_and_verify_manifest" in src
