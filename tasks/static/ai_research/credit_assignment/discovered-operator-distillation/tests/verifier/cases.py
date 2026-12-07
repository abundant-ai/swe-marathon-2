"""Private case definitions: performance cells, control cells, and the safety suite's seed.

``private/cases.json`` holds:

- ``salt``: integer used for probe and search seeds;
- ``performance``: cells ``{id, group: "train"|"heldout", family, params, budget, seeds}`` (evaluation mode);
- ``control``: cells ``{id, family, params, budget, seeds}`` (control mode);
- ``safety``: ``{seed, evaluation: {shape: count}, control: {shape: count}}``.

``private/references.json`` holds, per cell id, the best tuned reference:
``{best_name, best_params, best_area}`` for performance cells and
``{best_name, best_params, best_return}`` (normalized greedy return) for control cells.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from rulelab import envs
from rulelab.mdp import Instance

from verifier.contracts import EvaluationError
from verifier.heldout import HELDOUT


@dataclass(frozen=True)
class Cell:
    """One graded cell: an instance specification, a mode, a step budget and sampler seeds."""

    id: str
    group: str
    family: str
    params: dict[str, Any]
    mode: str
    budget: int
    seeds: tuple[int, ...]

    def instance(self) -> Instance:
        """Build the instance (training families from rulelab, held-out families from this package)."""
        builder = envs.FAMILIES.get(self.family) or HELDOUT.get(self.family)
        if builder is None:
            raise EvaluationError(f"unknown family {self.family}")
        return builder(**self.params)


def cells(raw: dict, key: str) -> list[Cell]:
    """Parse the cells listed under ``key`` (``performance`` or ``control``)."""
    mode = "control" if key == "control" else "evaluation"
    try:
        return [Cell(c["id"], c.get("group", "control"), c["family"], dict(c["params"]), mode, int(c["budget"]),
                     tuple(int(s) for s in c["seeds"])) for c in raw[key]]
    except (KeyError, TypeError, ValueError) as exc:
        raise EvaluationError(f"malformed {key} cells: {exc}") from exc


def load_private(private: Path) -> tuple[dict, dict]:
    """Read ``cases.json`` and ``references.json`` and check that every cell has a reference.

    Raises:
        EvaluationError: A file is missing or inconsistent.
    """
    try:
        raw = json.loads((private / "cases.json").read_text())
        refs = json.loads((private / "references.json").read_text())["cells"]
    except (OSError, ValueError, KeyError) as exc:
        raise EvaluationError(f"private inputs are missing or malformed: {exc}") from exc
    for cell in cells(raw, "performance"):
        if "best_area" not in refs.get(cell.id, {}):
            raise EvaluationError(f"no reference result for {cell.id}")
    for cell in cells(raw, "control"):
        if "best_return" not in refs.get(cell.id, {}):
            raise EvaluationError(f"no reference result for {cell.id}")
    if not isinstance(raw.get("salt"), int) or "safety" not in raw:
        raise EvaluationError("cases.json needs an integer salt and a safety section")
    return raw, refs


def quick_subset(items: list[Cell], per_family: int = 1) -> list[Cell]:
    """For local quick runs: the first ``per_family`` cells of each family, one seed each."""
    out, seen = [], {}
    for c in items:
        if seen.get((c.group, c.family), 0) < per_family:
            seen[(c.group, c.family)] = seen.get((c.group, c.family), 0) + 1
            out.append(Cell(c.id, c.group, c.family, c.params, c.mode, c.budget, c.seeds[:1]))
    return out
