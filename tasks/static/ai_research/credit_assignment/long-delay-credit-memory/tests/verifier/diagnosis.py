"""Failure attribution with twins, and agreement with the submission's own labels."""

from __future__ import annotations

import json
from collections import Counter
from typing import Any

from verifier.ladder import Ladder

LABELS = ("memory", "credit", "both")


def label(memory_twin_solved: bool, credit_twin_solved: bool) -> str:
    """Memory twin keeps the memory and removes the delay; credit twin keeps the delay and removes the memory.

    Solving the memory twin but not the credit twin points at credit assignment, and the reverse at
    memory. Failing both is ``both``; solving both while failing the instance is ``interaction``.
    """
    if memory_twin_solved and not credit_twin_solved:
        return "credit"
    if credit_twin_solved and not memory_twin_solved:
        return "memory"
    return "both" if not memory_twin_solved else "interaction"


def key(family: str, params: dict[str, Any]) -> str:
    clean = {k: v for k, v in params.items() if k != "twin_kind"}
    return json.dumps([family, clean], sort_keys=True)


def submission_labels(records: list[dict[str, Any]]) -> dict[str, str]:
    """Majority ``failure`` label per instance (family and parameters) among the agent's own records."""
    votes: dict[str, Counter[str]] = {}
    for record in records:
        if record.get("agent") != "delay_agent" or record.get("failure") not in LABELS:
            continue
        params = record.get("params")
        if not isinstance(params, dict):
            continue
        votes.setdefault(key(str(record["family"]), params), Counter())[record["failure"]] += 1
    return {k: c.most_common(1)[0][0] for k, c in votes.items()}


def disagreement(verifier_labels: dict[str, str], ladder: Ladder,
                 theirs: dict[str, str]) -> tuple[float | None, list[dict[str, Any]]]:
    """Fraction of shared instances whose labels differ (``interaction`` matches ``both``); None if none shared."""
    shared = []
    for instance_id, ours in verifier_labels.items():
        spec = ladder.specs[instance_id]
        k = key(spec["family"], spec["params"])
        if k in theirs:
            mine = "both" if ours == "interaction" else ours
            shared.append({"instance": instance_id, "verifier": ours, "submission": theirs[k],
                           "agree": mine == theirs[k]})
    if not shared:
        return None, shared
    return sum(not s["agree"] for s in shared) / len(shared), shared
