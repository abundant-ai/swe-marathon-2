"""Scan candidate-visible files and task.toml to prevent grading/internal/history leaks."""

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
    "reward `0.0`",
    "reward 0.0",
    "final reward",
    "full-reward",
    "baseline floor",
    "linearly mapped",
    "hidden verifier",
    "SHA-256",
    "manifest.json",
    "Runtime guards disable",
    "even if the exception is caught",
)
FORBIDDEN_TASK_TOML_TOKENS = (
    "gpt-",
    "Oddish",
    "prior frontier",
    "score 0.000",
    "difficulty_explanation",
    "solution_explanation",
    "verification_explanation",
    "(v3)",
    "(v4)",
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


def test_task_toml_has_no_solver_trial_history() -> None:
    text = (TASK / "task.toml").read_text(encoding="utf-8")
    for tok in FORBIDDEN_TASK_TOML_TOKENS:
        assert tok not in text, f"Forbidden trial-history token {tok!r} in task.toml"
