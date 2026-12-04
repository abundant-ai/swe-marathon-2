"""Scan candidate-visible files to guarantee no private grading thresholds or paths leak."""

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
