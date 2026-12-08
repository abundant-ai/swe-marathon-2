"""Regression checks for unrounded score_raw.json, reward curve math, and stale-reward cleanup."""

from __future__ import annotations

import json
from pathlib import Path

TASK = Path(__file__).resolve().parent.parent
MANIFEST = TASK / "tests" / "manifest.json"
VERIFY_PY = TASK / "tests" / "verify.py"


def compute_reward(
    score_raw: float,
    gates_passed: bool,
    reward_floor: float = 0.668,
    reward_target: float = 0.687,
) -> float:
    if not gates_passed:
        return 0.0
    return round(
        max(
            0.0,
            min(
                1.0,
                (score_raw - reward_floor) / (reward_target - reward_floor),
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
    assert abs(float(manifest["reward_floor"]) - 0.668) < 1e-9
    assert abs(float(manifest["reward_target"]) - 0.687) < 1e-9
    assert float(manifest["reward_floor"]) < float(manifest["reward_target"]) <= 1.0


def test_reward_curve_boundaries_and_gate_zeroing() -> None:
    assert compute_reward(0.668 - 0.05, True) == 0.0
    assert compute_reward(0.668, True) == 0.0
    mid = 0.5 * (0.668 + 0.687)
    assert abs(compute_reward(mid, True) - 0.5) < 1e-5
    assert compute_reward(0.687, True) == 1.0
    assert compute_reward(0.6885, True) == 1.0
    # Gate failure must force reward = 0.0 even when score_raw exceeds target
    assert compute_reward(0.6885, False) == 0.0


def test_unrounded_score_raw_reproduces_reward_at_rounding_boundary() -> None:
    """T3-05: 0.6779995648368833 rounds to 0.678000 (6dp), but exact replay must yield 0.999984."""
    boundary_raw = 0.6779995648368833
    assert round(boundary_raw, 6) == 0.678
    exact_reward = compute_reward(boundary_raw, True, 0.65, 0.678)
    assert exact_reward == 0.999984
    # JSON round-trip of unrounded IEEE 754 float preserves exact replay
    reloaded = json.loads(json.dumps({"score_raw": boundary_raw}))["score_raw"]
    assert compute_reward(reloaded, True, 0.65, 0.678) == exact_reward
    # Confirm verify.py stores raw_composite unrounded (not round(raw_composite, 6))
    src = VERIFY_PY.read_text(encoding="utf-8")
    assert 'details["score_raw"] = raw_composite' in src
    assert 'details["raw_composite"] = raw_composite' in src
    assert "round(raw_composite, 6)" not in src


def test_frontier_rsi_posthoc_rescaling_from_score_raw() -> None:
    best = 0.6916
    assert abs(compute_frontier_rsi(best, best, True) - 1.0) < 1e-9
    assert abs(compute_frontier_rsi(0.95 * best, best, True) - 0.5) < 1e-6
    assert compute_frontier_rsi(0.89 * best, best, True) == 0.0
    assert compute_frontier_rsi(best, best, False) == 0.0


def test_verifier_emits_score_raw_json_and_cleans_stale_rewards() -> None:
    src = VERIFY_PY.read_text(encoding="utf-8")
    assert '"score_raw.json"' in src
    assert '"score_raw"' in src
    assert '"formula_version": "v4"' in src
    assert '"reward.txt"' in src
    assert '"scores.json"' in src
    assert "_cleanup_stale_outputs" in src
    assert "_resolve_trusted_path" in src
