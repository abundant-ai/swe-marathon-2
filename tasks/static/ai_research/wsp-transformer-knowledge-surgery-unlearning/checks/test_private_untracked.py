"""Ensure binary checkpoints and private/staged test sets are git-ignored and absent from tracked sources."""

from __future__ import annotations

from pathlib import Path

TASK = Path(__file__).resolve().parent.parent


def test_gitignore_blocks_binary_and_private_assets() -> None:
    gi = (TASK / ".gitignore").read_text(encoding="utf-8")
    for pat in (
        "*.pt",
        "*.pth",
        "tests/private/",
        "tests/public_data/",
        "tests/hidden_*.pt",
        "experiment/",
    ):
        assert pat in gi, f"Missing .gitignore rule: {pat}"


def test_no_binary_checkpoints_in_task_tree() -> None:
    binaries = [
        p
        for p in list(TASK.rglob("*.pt")) + list(TASK.rglob("*.pth"))
        if "experiment" not in p.relative_to(TASK).parts
    ]
    assert binaries == [], f"Found unexpected binary files in tracked tree: {binaries}"
