"""Regression checks for score_raw.json schema, unrounded score_raw replay, and stale-reward cleanup."""

from __future__ import annotations

import json
from pathlib import Path

TASK = Path(__file__).resolve().parent.parent
MANIFEST = TASK / "tests" / "manifest.json"
VERIFY_PY = TASK / "tests" / "verify.py"


def compute_reward(
    score_raw: float,
    gates_passed: bool,
    reward_floor: float = 0.46,
    reward_target: float = 0.585,
) -> float:
    if not gates_passed:
        return 0.0
    return round(
        max(
            0.0,
            min(
                1.0,
                (score_raw - reward_floor) / max(1e-6, reward_target - reward_floor),
            ),
        ),
        6,
    )


def compute_frontier_rsi(
    score_raw: float, best_raw: float, gates_passed: bool
) -> float:
    if not gates_passed:
        return 0.0
    return max(0.0, min(1.0, (score_raw - 0.9 * best_raw) / (0.1 * best_raw)))


def test_manifest_thresholds_match_contract() -> None:
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    assert abs(float(manifest["reward_floor"]) - 0.46) < 1e-9
    assert abs(float(manifest["reward_target"]) - 0.585) < 1e-9
    assert float(manifest["reward_floor"]) < float(manifest["reward_target"]) <= 1.0


def test_reward_curve_boundaries_and_gate_zeroing() -> None:
    assert compute_reward(0.46 - 0.05, True) == 0.0
    assert compute_reward(0.46, True) == 0.0
    mid = 0.5 * (0.46 + 0.585)
    assert abs(compute_reward(mid, True) - 0.5) < 1e-5
    assert compute_reward(0.585, True) == 1.0
    assert compute_reward(0.586, True) == 1.0
    # Gate failure must force reward = 0.0 even when score_raw exceeds target
    assert compute_reward(0.586, False) == 0.0


def test_unrounded_score_raw_replays_exact_reward() -> None:
    # Unrounded score_raw preserves full float precision near boundary
    exact_raw = 0.46000049
    assert compute_reward(exact_raw, True) == round((exact_raw - 0.46) / 0.125, 6)
    src = VERIFY_PY.read_text(encoding="utf-8")
    assert 'details["score_raw"] = raw_composite' in src
    assert 'details["raw_composite"] = raw_composite' in src


def test_frontier_rsi_posthoc_rescaling_from_score_raw() -> None:
    best = 0.586
    assert abs(compute_frontier_rsi(best, best, True) - 1.0) < 1e-9
    assert abs(compute_frontier_rsi(0.95 * best, best, True) - 0.5) < 1e-6
    assert compute_frontier_rsi(0.89 * best, best, True) == 0.0
    assert compute_frontier_rsi(best, best, False) == 0.0


def test_verifier_emits_score_raw_json_and_cleans_stale_rewards() -> None:
    src = VERIFY_PY.read_text(encoding="utf-8")
    assert '"score_raw.json"' in src
    assert '"score_raw"' in src
    assert '"formula_version": "v3"' in src
    assert (
        'for stale_name in ("reward.txt", "reward.json", "score_raw.json", "scores.json"):'
        in src
    )
    assert "_resolve_trusted_path" in src
