"""The record format of ``results.json``."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from delay_lab.instance import Instance

REQUIRED = ("family", "params", "seed", "agent", "normalized_return")


def make_record(instance: Instance, seed: int, agent: str, normalized_return: float,
                **extra: Any) -> dict[str, Any]:
    """One ``results.json`` record.

    Args:
        instance: The instance trained on; its ``name`` is stored as
            ``instance`` (public instances are named in ``delay_lab.catalog``).
        seed: The training seed.
        agent: Agent name, for example ``delay_agent`` or a reference name.
        normalized_return: Normalized return of the trained policy.
        extra: Any further JSON-ready fields (confidence interval, wall time, ...).

    Returns:
        ``{"family", "params", "instance", "seed", "agent", "normalized_return", ...}``.
    """
    return {"family": instance.family.name, "params": instance.family.params, "instance": instance.name,
            "seed": int(seed), "agent": agent, "normalized_return": float(normalized_return), **extra}


def load_records(path: Path) -> list[dict[str, Any]]:
    """Read ``results.json``: a list of records, or ``{"records": [...]}``.

    Returns only well-formed records (all required keys, a finite normalized return).

    Raises:
        OSError, ValueError: The file cannot be read or is not JSON.
    """
    data = json.loads(Path(path).read_text())
    rows = data.get("records", []) if isinstance(data, dict) else data
    if not isinstance(rows, list):
        return []
    good = []
    for row in rows:
        if not isinstance(row, dict) or any(k not in row for k in REQUIRED):
            continue
        value = row["normalized_return"]
        if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
            good.append(row)
    return good
