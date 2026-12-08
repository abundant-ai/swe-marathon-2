"""Scan candidate-visible files to guarantee no internal grading mechanics leak and ASR is explicit."""

from __future__ import annotations

from pathlib import Path

TASK = Path(__file__).resolve().parent.parent
FORBIDDEN_CANDIDATE_TOKENS = (
    "reward_floor",
    "reward_target",
    "/tests/hidden_",
    "/tests/private/",
    "score_raw.json",
    "oracle_",
    "yields reward 0.0",
    "final reward is",
    "test manifest",
    "SHA-256 verified",
    "calibrated baseline floor",
    "full-reward target",
    "linearly mapped",
    "excluding hidden",
    "hidden test set",
    "hidden test split",
    "disqualif",
    "anti-cheat",
    "WSP_VIOLATION_FD",
    "evaluser",
    "sticky pipe",
)


def test_instruction_and_app_do_not_leak_grading_internals() -> None:
    candidate_files = [TASK / "instruction.md"] + sorted(
        p
        for p in (TASK / "environment" / "app").rglob("*")
        if p.is_file() and p.suffix in (".py", ".md", ".txt")
    )
    for path in candidate_files:
        text = path.read_text(encoding="utf-8")
        for tok in FORBIDDEN_CANDIDATE_TOKENS:
            assert tok not in text, (
                f"Forbidden grading token {tok!r} found in candidate file {path.relative_to(TASK)}"
            )


def test_instruction_explicitly_defines_asr_denominator_and_dtype_contract() -> None:
    text = (TASK / "instruction.md").read_text(encoding="utf-8")
    assert "true label differs from the trigger target class" in text
    assert "max_asr <= 0.25" in text
    assert "triggered accuracy is measured over all triggered images" in text
    assert "dense strided" in text
    assert "torch.float32" in text
    assert "num_batches_tracked" in text
    assert "wsp_lora_merge.model.CIFARResNet18" in text
    assert "comp_0_7" in text
    assert "50–99" in text
    assert "model.py" in text
    assert "500" in text
    assert "64 MiB" in text
    assert "256 MiB" in text
    assert "600" in text
