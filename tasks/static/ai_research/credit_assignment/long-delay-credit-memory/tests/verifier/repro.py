"""Re-run a sample of the submission's own reported results and flag overstatement."""

from __future__ import annotations

import math
import random
import statistics
from typing import Any

from delay_lab import catalog
from verifier.config import Scoring
from verifier.ladder import derive
from verifier.runner import RunRequest


def sample(records: list[dict[str, Any]], salt: int, scoring: Scoring) -> list[tuple[str, list[int], float, float]]:
    """``(public instance name, seeds, reported median, reported half-width)`` for the sampled instances."""
    public = catalog.public_instances()
    groups: dict[str, list[dict[str, Any]]] = {}
    for record in records:
        name = record.get("instance")
        if record.get("agent") != "delay_agent" or name not in public:
            continue
        if public[name].max_episode_steps > scoring.repro_max_steps:
            continue
        groups.setdefault(name, []).append(record)
    names = sorted(groups)
    random.Random(salt).shuffle(names)
    chosen = []
    for name in names[:scoring.repro_instances]:
        rows = groups[name][:3]
        seeds = [int(r["seed"]) for r in rows]
        values = [float(r["normalized_return"]) for r in rows]
        widths = [float(r.get("ci_half_width", 0.0)) for r in rows
                  if isinstance(r.get("ci_half_width"), (int, float)) and math.isfinite(r["ci_half_width"])]
        chosen.append((name, seeds, statistics.median(values), max(widths) if widths else 0.0))
    return chosen


def requests(chosen: list[tuple[str, list[int], float, float]], salt: int) -> list[RunRequest]:
    out = []
    for name, seeds, _, _ in chosen:
        inst = catalog.get(name)
        for seed in seeds:
            out.append(RunRequest(f"public:{name}", inst, seed, derive(salt, "repro-env", name, seed),
                                  derive(salt, "repro-eval", name, seed), "repro"))
    return out


def overstated(reported: float, half_width: float, rerun: list[float], margin: float) -> bool:
    """Reported median above the re-run median by more than the margin or the reported interval."""
    return reported - statistics.median(rerun) > max(margin, half_width)
