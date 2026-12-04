"""Scan candidate-visible files to guarantee no private grading mechanics, thresholds, or paths leak."""

from __future__ import annotations

import re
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
    "linearly mapped",
    "baseline floor",
    "full-reward",
    "final reward",
    "yields reward",
    "SHA-256",
    "manifest.json",
    "recorded as a violation",
    "runtime sandbox",
    "runtime guard",
    "disqualif",
    "sticky",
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
        assert not re.search(r"\breward\b", low), (
            f"Word 'reward' found in candidate-visible file {path.relative_to(TASK)}"
        )


def test_instruction_explicitly_discloses_public_contract_limits() -> None:
    inst = (TASK / "instruction.md").read_text(encoding="utf-8")
    for required in (
        "torch.strided",
        "num_batches_tracked",
        "model.py",
        "immutable",
        "500",
        "64 MiB",
        "256 MiB",
        "720",
    ):
        assert required in inst, (
            f"instruction.md missing public contract disclosure {required!r}"
        )
