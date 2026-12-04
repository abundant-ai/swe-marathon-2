"""Scoring of one controller program against the reference responses.

A session is a list of input lines with the reference's response block for each. A step matches
when the program's block for it equals the reference block byte for byte. Steps the program never
answered (it stopped, timed out or sent a malformed frame) never match, and neither does a step
after whose final frame the program wrote anything more before the next line was sent.

A checkpoint is a step whose reference block is decisive. Checkpoint j at step t is earned when
steps max(0, t - WINDOW) .. t all match.

A session of n steps and K checkpoints, with e checkpoints earned and m steps matched, scores

    0.6 x (e / K) x (m / n)  +  0.4 x [every step matches and the program then ended cleanly]

where ending cleanly means nothing more on its output, an exit once its input closed and no
process left behind. Every step therefore counts: a wrong, missing or padded block anywhere costs
the 0.4 exact-session share and its share of m / n, and the checkpoint share still ranks partial
work by the decisive steps. Only an exact session that ends cleanly scores 1.

The reward is the weighted mean of family means; every family's denominator is its fixed
session count, so a session that never ran counts 0.
"""

from __future__ import annotations

WINDOW = 3
WEIGHTS = {"F1": 8, "F2": 32, "F3": 28, "F4": 22, "F5": 10}
EXACT_TENTHS = 4  # the exact-session share, in tenths of a session
CLEAN_END = "eof-clean"
# appended by the runner to a step after whose final frame more output arrived; never a frame
EXTRA_OUTPUT = "<output after the final frame>"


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


def step_matches(
    reference: list[list[str]], answered: list[list[str] | None]
) -> list[bool]:
    """Per reference step: the program's block for it equals the reference block."""
    out = []
    for i, ref in enumerate(reference):
        got = answered[i] if i < len(answered) else None
        out.append(got is not None and got == ref)
    return out


def session_credit(
    reference: list[list[str]], answered: list[list[str] | None], checkpoints: list[int]
) -> int:
    """Number of checkpoints earned. `answered[i]` is None when step i got no full answer."""
    match = step_matches(reference, answered)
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
    """0.6 x checkpoint share x step-match share, plus 0.4 for an exact session that ended
    cleanly."""
    match = step_matches(reference, answered)
    earned = 0
    for t in checkpoints:
        if all(match[max(0, t - WINDOW) : t + 1]):
            earned += 1
    n = len(reference)
    k = len(checkpoints)
    m = sum(match)
    exact = end == CLEAN_END and len(answered) == n and m == n
    # one division of integers, so that a perfect session scores exactly 1
    return (
        (10 - EXACT_TENTHS) * earned * m + (EXACT_TENTHS * k * n if exact else 0)
    ) / (10 * k * n)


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
