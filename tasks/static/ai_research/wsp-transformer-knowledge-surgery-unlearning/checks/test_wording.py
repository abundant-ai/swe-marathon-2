"""Scan candidate-visible files to guarantee no private grading thresholds, verifier internals, or paths leak."""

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
    "hidden verifier",
    "hidden evaluation",
    "final reward",
    "baseline floor",
    "full-reward",
    "SHA-256",
    "enforced by the verifier",
    "mirroring the v3",
    "manifest.json",
    "runtime guard",
    "permanently recorded",
    "violation pipe",
    "WSP_VIOLATION_FD",
)


def test_instruction_and_app_do_not_leak_grading_internals() -> None:
    candidate_files = [TASK / "instruction.md"] + sorted(
        p
        for p in (TASK / "environment" / "app").rglob("*")
        if p.is_file() and p.suffix in (".py", ".md", ".txt")
    )
    for path in candidate_files:
        text = path.read_text(encoding="utf-8")
        low = text.lower()
        for tok in FORBIDDEN_CANDIDATE_TOKENS:
            assert tok.lower() not in low, (
                f"Forbidden grading token {tok!r} found in candidate file {path.relative_to(TASK)}"
            )
