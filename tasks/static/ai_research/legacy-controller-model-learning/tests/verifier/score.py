"""Scoring of one controller program against the reference responses.

A session is a list of input lines with the reference's response block for each. A checkpoint is
a step whose reference block is decisive. Checkpoint j at step t earns 1 when the program's
blocks for steps max(0, t - WINDOW) .. t all equal the reference blocks byte for byte. Steps the
program never answered (it stopped, timed out or sent a malformed final frame) never match.

A session scores 0.9 x (checkpoints earned) / (checkpoints in the session), plus 0.1 when every
response block of the session matches and the program then ended cleanly (nothing more on its
output, an exit once its input closed, no process left behind).

The reward is the weighted mean of family means; every family's denominator is its fixed
session count, so a session that never ran counts 0.
"""

from __future__ import annotations

WINDOW = 3
WEIGHTS = {"F1": 8, "F2": 32, "F3": 28, "F4": 22, "F5": 10}
EXACT_TENTHS = 1  # the exact-session share, in tenths of a session
CLEAN_END = "eof-clean"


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


def session_score(
    reference: list[list[str]],
    answered: list[list[str] | None],
    checkpoints: list[int],
    end: str,
) -> float:
    """0.9 x the checkpoint share, plus 0.1 for an exact session that ended cleanly."""
    earned = session_credit(reference, answered, checkpoints)
    exact = (
        end == CLEAN_END
        and len(answered) == len(reference)
        and all(a is not None and a == r for a, r in zip(answered, reference))
    )
    k = len(checkpoints)
    # one division of integers, so that a perfect session scores exactly 1
    return ((10 - EXACT_TENTHS) * earned + (EXACT_TENTHS * k if exact else 0)) / (
        10 * k
    )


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
