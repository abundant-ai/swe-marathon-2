"""Scoring of one controller program against the reference responses.

A session is a list of input lines with the reference's response block for each. A checkpoint is
a step whose reference block is decisive. Checkpoint j at step t earns 1 when the program's
blocks for steps max(0, t - WINDOW) .. t all equal the reference blocks byte for byte. A session
scores (checkpoints earned) / (checkpoints in the session). Steps the program never answered
(it stopped, timed out or sent a malformed final frame) never match.

The reward is the weighted mean of family means; every family's denominator is its fixed
session count, so a session that never ran counts 0.
"""

from __future__ import annotations

WINDOW = 3
WEIGHTS = {"F1": 15, "F2": 25, "F3": 25, "F4": 20, "F5": 15}
FINAL_PREFIXES = ("OK", "ER ", "NK ", "BZ")


def is_final(frame: str) -> bool:
    """A final frame is OK, OK <data>, ER <nn>, NK <nn> or BZ."""
    if frame == "OK" or frame == "BZ":
        return True
    if frame.startswith("OK "):
        return True
    if (frame.startswith(("ER ", "NK "))) and len(frame) == 5:
        return frame[3:].isdigit()
    return False


def is_intermediate(frame: str) -> bool:
    return frame.startswith(("EV ", "DT "))


def session_credit(
    reference: list[list[str]], answered: list[list[str] | None], checkpoints: list[int]
) -> int:
    """Number of checkpoints earned. `answered[i]` is None when step i got no full answer."""
    match = []
    for i, ref in enumerate(reference):
        got = answered[i] if i < len(answered) else None
        match.append(got is not None and got == ref)
    earned = 0
    for t in checkpoints:
        lo = max(0, t - WINDOW)
        if all(match[lo : t + 1]):
            earned += 1
    return earned


def reward(
    family_scores: dict[str, list[float]], family_sizes: dict[str, int]
) -> float:
    """Weighted mean of family means over fixed denominators."""
    total_w = sum(WEIGHTS.values())
    r = 0.0
    for fam, w in WEIGHTS.items():
        n = family_sizes[fam]
        r += w * (sum(family_scores.get(fam, [])) / n if n else 0.0)
    return r / total_w
