"""Matching the names people type against the names we know."""

from __future__ import annotations

import difflib


def simplify(text):
    return " ".join((text or "").lower().replace(".", " ").replace(",", " ").split())


def closest(name, aliases):
    """The known alias most like `name`, or None when no alias is known."""
    want = simplify(name)
    best, best_score = None, -1.0
    for alias in sorted(aliases):
        got = simplify(alias)
        if got == want:
            return alias
        score = difflib.SequenceMatcher(None, want, got).ratio()
        if score > best_score:
            best, best_score = alias, score
    return best
