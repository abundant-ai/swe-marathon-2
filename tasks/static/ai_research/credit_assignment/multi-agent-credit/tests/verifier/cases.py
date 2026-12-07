"""The private case set and the precomputed reference results.

``ladder.json`` lists cases. Each has an ``id``, a ``group`` (``consistency``,
``stability``, ``accuracy``, or ``control``), an ``instance`` (the fields of
``coop_lab.instances.Instance``, with ``delivery`` as a dict), a step
budget, checkpoints, and seeds for its data and probe windows.
``reference_results.json`` holds, per case, what the best tuned reference
reached and a digest of the exact quantities it was measured against.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from coop_lab.delivery import Delivery
from coop_lab.instances import Instance
from verifier.contracts import EvaluationError

GROUPS = ("consistency", "stability", "accuracy", "control")


@dataclass(frozen=True)
class Case:
    """One private case.

    Attributes:
        id: Unique name.
        group: Which check uses it.
        instance: The instance description.
        steps: Environment steps of the run.
        checkpoints: Steps at which the learner is measured.
        data_seed: Seed of the behavior episodes.
        probe_seed: Seed of the probe windows (evaluation groups).
        fidelity: Whether gradient fidelity is measured at the last checkpoint.
    """

    id: str
    group: str
    instance: Instance
    steps: int
    checkpoints: tuple[int, ...]
    data_seed: int
    probe_seed: int
    fidelity: bool

    def digest(self) -> str:
        """SHA-256 of the case description, to tie reference results to it."""
        return case_digest(self.raw())

    def raw(self) -> dict[str, Any]:
        """The case as stored."""
        inst = self.instance
        fields = {k: getattr(inst, k) for k in inst.__dataclass_fields__}
        fields["delivery"] = {"mode": inst.delivery.mode, "delay": inst.delivery.delay,
                              "window": inst.delivery.window}
        fields["epsilon"] = list(inst.epsilon) if isinstance(inst.epsilon, tuple) else inst.epsilon
        return {"id": self.id, "group": self.group, "instance": fields, "steps": self.steps,
                "checkpoints": list(self.checkpoints), "data_seed": self.data_seed, "probe_seed": self.probe_seed,
                "fidelity": self.fidelity}


def case_digest(raw: dict[str, Any]) -> str:
    """SHA-256 of a stored case."""
    return hashlib.sha256(json.dumps(raw, sort_keys=True).encode()).hexdigest()


def parse_case(raw: dict[str, Any]) -> Case:
    """Build a case from its stored form."""
    fields = dict(raw["instance"])
    fields["delivery"] = Delivery(**fields["delivery"])
    if isinstance(fields.get("epsilon"), list):
        fields["epsilon"] = tuple(fields["epsilon"])
    return Case(id=raw["id"], group=raw["group"], instance=Instance(**fields), steps=int(raw["steps"]),
                checkpoints=tuple(int(c) for c in raw["checkpoints"]), data_seed=int(raw["data_seed"]),
                probe_seed=int(raw["probe_seed"]), fidelity=bool(raw.get("fidelity", False)))


def load_cases(path: Path) -> tuple[Case, ...]:
    """Read ``ladder.json``.

    Raises:
        EvaluationError: Missing, malformed, or duplicate cases.
    """
    try:
        raw = json.loads(path.read_text())
        cases = tuple(parse_case(c) for c in raw["cases"])
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise EvaluationError(f"cannot read the private cases: {exc}") from exc
    ids = [c.id for c in cases]
    if len(set(ids)) != len(ids) or any(c.group not in GROUPS for c in cases):
        raise EvaluationError("private cases have duplicate ids or unknown groups")
    for group in GROUPS:
        if not any(c.group == group for c in cases):
            raise EvaluationError(f"private cases have no {group} case")
    return cases


def load_references(path: Path, cases: tuple[Case, ...]) -> dict[str, dict[str, Any]]:
    """Read ``reference_results.json`` and check it covers every case as currently defined.

    Raises:
        EvaluationError: A case has no result, or its result was computed for different parameters.
    """
    try:
        results = json.loads(path.read_text())["cases"]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise EvaluationError(f"cannot read the reference results: {exc}") from exc
    for case in cases:
        entry = results.get(case.id)
        if entry is None or entry.get("case_digest") != case.digest():
            raise EvaluationError(f"reference result for {case.id} is missing or stale")
    return results


def truth_summary(*arrays: np.ndarray) -> list[float]:
    """Sum and sum of squares of each array of exact quantities, to detect solver drift."""
    out = []
    for a in arrays:
        a = np.asarray(a, dtype=np.float64)
        out += [float(a.sum()), float((a ** 2).sum())]
    return out


def same_truth(stored: list[float], current: list[float], rtol: float = 1e-6) -> bool:
    """Whether two truth summaries agree within ``rtol`` of their scale."""
    if len(stored) != len(current):
        return False
    scale = max([1.0] + [abs(x) for x in stored])
    return all(abs(a - b) <= rtol * scale for a, b in zip(stored, current, strict=True))
