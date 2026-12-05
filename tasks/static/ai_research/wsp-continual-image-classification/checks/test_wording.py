"""Scan candidate-visible files to guarantee no private grading thresholds, paths, or internal framing leak."""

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
    "hidden test verifier",
    "hidden streaming evaluator",
    "hidden test-stream",
    "linearly mapped",
    "full-reward target",
    "baseline floor",
    "yields reward",
    "final reward is",
    "Oddish",
    "recorded permanently",
    "Full evaluation enforces",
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


def test_instruction_documents_numeric_and_interface_contracts() -> None:
    inst = (TASK / "instruction.md").read_text(encoding="utf-8")
    for required in (
        "begin_tta_stream",
        "dense strided `torch.float32`",
        "1e5",
        "num_batches_tracked",
        "24 MiB",
        "70%",
        "base_stream_acc",
        "500 files",
        "64 MiB",
        "256 MiB",
        "300-second",
        "immutable",
    ):
        assert required in inst, (
            f"Missing required contract token in instruction.md: {required!r}"
        )
