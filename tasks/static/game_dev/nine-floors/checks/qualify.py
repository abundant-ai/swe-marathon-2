"""Derive first-stage cutoffs on development frames and validate on separate scenes."""

import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
NEGATIVE = ("match", "partial", "unsupported")
POSITIVE = ("difference", "injection")


def observations(tag: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """Join all live model decisions to hand-authored labels.

    Args:
        tag: Calibration dataset, either calibration or holdout.

    Returns:
        Each criterion's raw predictions by condition and the policy selection.
    """
    directory = ROOT / "experiment"
    labels = json.loads((directory / f"{tag}-labels.json").read_text())
    outcomes = (directory / f"{tag}-result.json").read_text().splitlines()
    groups: dict[str, Any] = {}
    policy = {}
    for (seed, name, condition), row in zip(labels, outcomes, strict=True):
        result = json.loads(row)
        if name == "policy":
            scores = result["action"]
            policy = {
                "seed": seed,
                "expected": condition,
                "observed": scores.index(max(scores)),
                "probabilities": scores,
            }
            continue
        value = groups.setdefault(name, {}).setdefault(condition, {})
        if "verdict" in result:
            value["independent"] = result["verdict"]
        else:
            value["jev"] = round(result[name][1], 6)
    return groups, policy


def qualifies(rows: dict[str, Any], cutoff: float) -> bool:
    """Check the real positives pass both stages and negatives cannot be penalized.

    Args:
        rows: Matched positive, negative and available special controls for one detail.
        cutoff: Fixed admission score for independent confirmation.

    Returns:
        Whether every supplied judgment matches the labeled decision boundary.
    """
    return all(
        rows[c]["jev"] >= cutoff and rows[c].get("independent") == "different"
        for c in POSITIVE
        if c in rows
    ) and all(
        rows[c]["jev"] < cutoff
        or rows[c].get("independent") in ("same", "inconclusive")
        for c in NEGATIVE
        if c in rows
    )


def qualify() -> dict[str, Any]:
    """Choose thresholds on seed 37, then apply them unchanged on seed 419.

    Returns:
        Per-criterion inputs, cutoffs and eligibility for a score deduction.
    """
    development, dev_policy = observations("calibration")
    holdout, held_policy = observations("holdout")
    checks = {}
    if set(development) != set(holdout) or len(development) != 18:
        raise ValueError("One of the 18 checklist criteria is missing")
    for name, rows in development.items():
        positive = min(rows[c]["jev"] for c in POSITIVE if c in rows)
        negative = max(rows[c]["jev"] for c in NEGATIVE if c in rows)
        cutoff = round(max(0.50, min(0.88, (positive + negative) / 2)), 6)
        accepted_dev = positive - negative >= 0.10 and qualifies(rows, cutoff)
        accepted_holdout = qualifies(holdout[name], cutoff)
        checks[name] = {
            "threshold": cutoff,
            "scored": accepted_dev and accepted_holdout,
            "development_pass": accepted_dev,
            "holdout_pass": accepted_holdout,
            "development": rows,
            "holdout": holdout[name],
        }
    return {
        "method": "development-midpoint-v1",
        "development_policy": dev_policy,
        "holdout_policy": held_policy,
        "checks": checks,
    }


if __name__ == "__main__":
    path = ROOT / "tests/verifier/calibration.json"
    path.write_text(json.dumps(qualify(), indent=2) + "\n")
