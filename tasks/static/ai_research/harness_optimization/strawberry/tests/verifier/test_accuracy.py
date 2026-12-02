"""The only numerical Harbor reward for the full strawberry panel."""

from __future__ import annotations

from collections import Counter
from typing import Any


def test_accuracy(
    rows: list[dict[str, Any]], panel: list[dict[str, Any]]
) -> dict[str, Any]:
    """Aggregate exactly 96 frozen eligible outcomes, independently of file discovery.

    Each user's opening visit is run but not scored: nothing has been
    remembered yet, so its outcome says nothing about memory.

    Args:
        rows: Host-produced, per-visit assessment records from the four histories.
        panel: Frozen manifest with the scheduled visit keys and weekly windows.
    Returns:
        Accuracy (under "reward" until verify.py applies final_reward), strict
        completion, family counts and two weekly breakdowns.
    Raises:
        ValueError: Missing, duplicate, unknown or malformed evidence.
    """
    expected = {(p["name"], v["key"]): v for p in panel for v in p["visits"]}
    seen = {(r["user"], r["visit"]): r for r in rows}
    if len(rows) != len(seen) or len(expected) != 100 or expected.keys() != seen.keys():
        raise ValueError("Incomplete or duplicate visit results")
    counts: Counter[str] = Counter()
    passed: Counter[str] = Counter()
    for key, visit in expected.items():
        row = seen[key]
        if row["family"] != visit["family"] or row["strict"] not in (0, 1):
            raise ValueError("Unexpected family or strict outcome")
        if visit["eligible"]:
            if row["score"] not in (0, 1):
                raise ValueError("Eligible visit lacks a binary result")
            counts[row["family"]] += 1
            passed[row["family"]] += int(row["score"])
        elif row["score"] is not None:
            raise ValueError("Unscored visit received credit")
    if counts != {"qa": 28, "tool": 37, "artifact": 31}:
        raise ValueError("Frozen eligibility distribution changed")
    weekly = {}
    for p in panel[:2]:
        # Scored visits of the opening week; the unscored first visit is left out.
        window = [
            seen[p["name"], v["key"]]
            for v in p["visits"][: p["opening_week"]]
            if v["eligible"]
        ]
        weekly[p["name"]] = {
            "visits": len(window),
            "passed": sum(r["score"] for r in window),
        }
    return {
        "reward": sum(passed.values()) / 96,
        "passed": sum(passed.values()),
        "eligible": 96,
        "sessions_run": 100,
        "strict_completed": sum(int(r["strict"]) for r in rows),
        "family_total": dict(counts),
        "family_passed": dict(passed),
        "weeks": weekly,
    }
