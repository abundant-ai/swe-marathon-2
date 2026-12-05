"""Regression checks for score_raw.json schema, unrounded replay, exact Fraction retention gates, and manifest integrity."""

from __future__ import annotations

import json
from fractions import Fraction
from pathlib import Path

TASK = Path(__file__).resolve().parent.parent
MANIFEST = TASK / "tests" / "manifest.json"
VERIFY_PY = TASK / "tests" / "verify.py"
EVAL_DEV_PY = TASK / "environment" / "app" / "eval_dev.py"


def compute_reward_exact(
    score_raw: float,
    gates_passed: bool,
    reward_floor: float = 0.915,
    reward_target: float = 0.96,
) -> float:
    if not gates_passed:
        return 0.0
    return max(
        0.0,
        min(1.0, (score_raw - reward_floor) / max(1e-12, reward_target - reward_floor)),
    )


def compute_frontier_rsi(
    score_raw: float, best_raw: float, gates_passed: bool
) -> float:
    if not gates_passed:
        return 0.0
    return max(0.0, min(1.0, (score_raw - 0.9 * best_raw) / (0.1 * best_raw)))


def test_manifest_thresholds_and_sha256_completeness() -> None:
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    assert abs(float(manifest["reward_floor"]) - 0.915) < 1e-12
    assert abs(float(manifest["reward_target"]) - 0.96) < 1e-12
    assert float(manifest["reward_floor"]) < float(manifest["reward_target"]) <= 1.0
    for key in (
        "base_transformer_sha256",
        "edit_spec_sha256",
        "retain_cal_sha256",
        "tokenizer_sha256",
        "hidden_eval_sha256",
    ):
        val = manifest[key]
        assert isinstance(val, str) and len(val) == 64
        int(val, 16)


def test_reward_curve_boundaries_and_unrounded_replay() -> None:
    assert compute_reward_exact(0.915 - 0.05, True) == 0.0
    assert compute_reward_exact(0.915, True) == 0.0
    mid = 0.5 * (0.915 + 0.96)
    assert abs(compute_reward_exact(mid, True) - 0.5) < 1e-12
    assert compute_reward_exact(0.96, True) == 1.0
    assert compute_reward_exact(0.9757, True) == 1.0
    assert compute_reward_exact(0.9757, False) == 0.0

    # Exact unrounded score_raw replay check (no 6-decimal truncation drift)
    raw = 0.9312345678912345
    r1 = compute_reward_exact(raw, True, 0.915, 0.960)
    r_from_json = compute_reward_exact(json.loads(json.dumps(raw)), True, 0.915, 0.960)
    assert abs(r1 - r_from_json) < 1e-15


def test_exact_88_percent_retention_fraction_boundaries() -> None:
    gate = Fraction(88, 100)
    # Hidden eval exact 0.88: 1848/2100 and 880/1000 MUST PASS
    se_exact = Fraction(60, 100) * Fraction(1848, 2100) + Fraction(40, 100) * Fraction(
        880, 1000
    )
    assert se_exact == gate
    assert se_exact >= gate

    # One count below: 1847/2100 MUST FAIL
    se_below = Fraction(60, 100) * Fraction(1847, 2100) + Fraction(40, 100) * Fraction(
        880, 1000
    )
    assert se_below < gate

    # Hidden eval overall exact 0.88: 3080/3500, 2640/3000, 1320/1500 MUST PASS
    ov_exact = (
        Fraction(35, 100) * Fraction(3080, 3500)
        + Fraction(35, 100) * Fraction(2640, 3000)
        + Fraction(30, 100) * Fraction(1320, 1500)
    )
    assert ov_exact == gate
    assert ov_exact >= gate

    ov_below = (
        Fraction(35, 100) * Fraction(3079, 3500)
        + Fraction(35, 100) * Fraction(2640, 3000)
        + Fraction(30, 100) * Fraction(1320, 1500)
    )
    assert ov_below < gate

    # Dev eval exact 0.88: 511/630 and 295/300 MUST PASS
    dev_exact = Fraction(60, 100) * Fraction(511, 630) + Fraction(40, 100) * Fraction(
        295, 300
    )
    assert dev_exact == gate
    assert dev_exact >= gate


def test_frontier_rsi_posthoc_rescaling_from_score_raw() -> None:
    best = 0.9757
    assert abs(compute_frontier_rsi(best, best, True) - 1.0) < 1e-9
    assert abs(compute_frontier_rsi(0.95 * best, best, True) - 0.5) < 1e-6
    assert compute_frontier_rsi(0.89 * best, best, True) == 0.0
    assert compute_frontier_rsi(best, best, False) == 0.0


def test_verifier_and_dev_use_exact_fractions_and_unrounded_score_raw() -> None:
    v_src = VERIFY_PY.read_text(encoding="utf-8")
    d_src = EVAL_DEV_PY.read_text(encoding="utf-8")
    for src in (v_src, d_src):
        assert "from fractions import Fraction" in src
        assert "SAME_ENTITY_RETAIN_GATE_FRAC = Fraction(88, 100)" in src
        assert "OVERALL_RETAIN_GATE_FRAC = Fraction(88, 100)" in src
        assert "t.dtype != torch.float32" in src
    assert '"score_raw.json"' in v_src
    assert '"formula_version": "v4"' in v_src
    assert 'details["score_raw"] = raw_composite' in v_src
    assert 'details["raw_composite"] = raw_composite' in v_src
    assert "WSP_VIOLATION_FD" in v_src
    assert "load_and_validate_manifest" in v_src
