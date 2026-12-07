"""Write the reward and the evidence files."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from verifier.contracts import VerificationResult

REWARD_FILES = ("reward.txt", "reward.json")


def clear_rewards(output: Path) -> None:
    """Remove stale reward files before an evaluation starts."""
    for name in REWARD_FILES:
        (output / name).unlink(missing_ok=True)


def _clean(value: Any) -> Any:
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if isinstance(value, dict):
        return {str(k): _clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean(v) for v in value]
    if hasattr(value, "item") and getattr(value, "shape", None) == ():
        return _clean(value.item())
    return value


def write_report(output: Path, result: VerificationResult, judges_skipped: bool) -> None:
    """Write ``details.json`` and ``metrics.json`` first, then the reward files last."""
    checks = [{"requirement": c.requirement, "status": c.status, "explanation": c.explanation,
               "metrics": dict(c.metrics)} for c in result.checks]
    (output / "details.json").write_text(json.dumps(_clean({c.requirement: c.details for c in result.checks}),
                                                    indent=1, default=str))
    summary = {"passed": result.passed, "metrics": dict(result.metrics), "checks": checks,
               "judges_skipped": judges_skipped}
    (output / "metrics.json").write_text(json.dumps(_clean(summary), indent=2))
    reward = float(result.metrics["reward"])
    (output / "reward.json").write_text(json.dumps({"reward": reward}))
    (output / "reward.txt").write_text(f"{reward:.6f}\n")
