"""Locate task sources and ignored outputs for development and packaging scripts."""

from pathlib import Path

TASK_ROOT = Path(__file__).resolve().parent.parent
REPOSITORY_ROOT = TASK_ROOT.parents[4]
EXPERIMENT_ROOT = TASK_ROOT / "experiment"
# Source records for the public examples, with their original IDs and categories.
# The candidate-visible references omit those fields.
PUBLIC_CASES = TASK_ROOT / "scripts/public_cases.json"
