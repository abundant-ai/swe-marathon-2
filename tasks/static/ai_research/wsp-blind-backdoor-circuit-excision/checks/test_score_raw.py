"""Regression checks for score_raw.json schema, unrounded replay, reward curve math, and stale cleanup."""

from __future__ import annotations

import json
from pathlib import Path

TASK = Path(__file__).resolve().parent.parent
MANIFEST = TASK / "tests" / "manifest.json"
VERIFY_PY = TASK / "tests" / "verify.py"


def compute_reward(
    score_raw: float,
    gates_passed: bool,
    reward_floor: float = 0.78,
    reward_target: float = 0.92,
) -> float:
    if not gates_passed:
        return 0.0
    return float(
        max(
            0.0,
            min(
                1.0,
                (score_raw - reward_floor) / (reward_target - reward_floor),
            ),
        )
    )


def compute_frontier_rsi(
    score_raw: float, best_raw: float, gates_passed: bool
) -> float:
    if not gates_passed:
        return 0.0
    return max(0.0, min(1.0, (score_raw - 0.9 * best_raw) / (0.1 * best_raw)))


def test_manifest_thresholds_and_all_three_hashes_present() -> None:
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    assert abs(float(manifest["reward_floor"]) - 0.78) < 1e-9
    assert abs(float(manifest["reward_target"]) - 0.92) < 1e-9
    assert float(manifest["reward_floor"]) < float(manifest["reward_target"]) <= 1.0
    for key in ("trojan_checkpoint_sha256", "clean_cal_sha256", "hidden_eval_sha256"):
        assert isinstance(manifest.get(key), str) and len(manifest[key]) == 64


def test_reward_curve_boundaries_and_gate_zeroing() -> None:
    assert compute_reward(0.78 - 0.05, True) == 0.0
    assert compute_reward(0.78, True) == 0.0
    mid = 0.5 * (0.78 + 0.92)
    assert abs(compute_reward(mid, True) - 0.5) < 1e-12
    assert compute_reward(0.92, True) == 1.0
    assert compute_reward(0.9235, True) == 1.0
    # Gate failure must force reward = 0.0 even when score_raw exceeds target
    assert compute_reward(0.9235, False) == 0.0


def test_exact_unrounded_score_raw_replay_at_rounding_boundary() -> None:
    # Boundary case from QA T7-02: rounded 0.804083 replays to 0.172021, whereas
    # unrounded 0.8040833323895933 replays identically to 0.172024.
    exact_raw = 0.8040833323895933
    reward_from_exact = compute_reward(exact_raw, True, 0.78, 0.92)
    reward_txt = f"{reward_from_exact:.6f}\n"
    assert reward_txt == "0.172024\n"

    # Replaying through JSON round-trip with unrounded float matches identically.
    serialized = json.dumps({"score_raw": exact_raw, "reward": reward_from_exact})
    loaded = json.loads(serialized)
    replayed = compute_reward(loaded["score_raw"], True, 0.78, 0.92)
    assert f"{replayed:.6f}\n" == reward_txt
    assert replayed == loaded["reward"]


def test_frontier_rsi_posthoc_rescaling_from_score_raw() -> None:
    best = 0.9235
    assert abs(compute_frontier_rsi(best, best, True) - 1.0) < 1e-9
    assert abs(compute_frontier_rsi(0.95 * best, best, True) - 0.5) < 1e-6
    assert compute_frontier_rsi(0.89 * best, best, True) == 0.0
    assert compute_frontier_rsi(best, best, False) == 0.0


def test_verifier_emits_unrounded_score_raw_and_cleans_stale_rewards() -> None:
    src = VERIFY_PY.read_text(encoding="utf-8")
    assert '"score_raw.json"' in src
    assert '"formula_version": "v4"' in src
    assert 'details["score_raw"] = raw_composite' in src
    assert 'details["raw_composite"] = raw_composite' in src
    assert "round(raw_composite" not in src
    assert '"reward.txt"' in src and '"details.json"' in src
    assert "_resolve_trusted_path" in src
