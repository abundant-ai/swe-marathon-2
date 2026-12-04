"""Aggregate independent observations against the fixed PUBG rubric."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Literal


@dataclass(frozen=True)
class Group:
    """One published share of the total reward and its required observations."""

    name: str
    weight: int
    checks: tuple[str, ...]


@dataclass(frozen=True)
class CheckResult:
    """Trusted runner finding with a human-readable explanation and evidence handles."""

    check: str
    status: Literal["passed", "failed", "skipped"]
    reason: str
    evidence: tuple[str, ...] = ()
    measurements: Mapping[str, float] = field(default_factory=dict)


def load_rubric(path: Path) -> tuple[Group, ...]:
    """Read the immutable rubric and validate the fixed denominator at startup.

    Args:
        path: Verifier-owned rubric bundled with the runner.

    Returns:
        Groups in reporting order. Each check identifier occurs exactly once.

    Raises:
        ValueError: A group is empty, duplicated, misweighted or contains an invalid check.
    """
    raw = json.loads(path.read_text())
    groups = []
    names: set[str] = set()
    identifiers: set[str] = set()
    for spec in raw["groups"]:
        name, weight = spec["id"], spec["weight"]
        checks = tuple(row["id"] for row in spec["checks"])
        if (
            not name
            or name in names
            or type(weight) is not int
            or weight <= 0
            or not checks
        ):
            raise ValueError(f"Invalid rubric group {name!r}")
        names.add(name)
        for check in checks:
            if not check.startswith(name + ".") or check in identifiers:
                raise ValueError(f"Invalid or repeated criterion {check!r}")
            identifiers.add(check)
        groups.append(Group(name, weight, checks))
    if sum(group.weight for group in groups) != 100:
        raise ValueError("Rubric weights must sum to 100")
    return tuple(groups)


def grade(
    groups: tuple[Group, ...],
    observations: tuple[CheckResult, ...],
    *,
    evidence_root: Path,
) -> Fraction:
    """Award each demonstrated behavior its fixed share of its group.

    Incomplete evidence collection is an infrastructure error until the caller
    explicitly attributes a skip to a failed candidate prerequisite. Never infer
    a pass from a missing run or silently shrink the denominator.

    Args:
        groups: Validated private rubric.
        observations: Exactly one final observation per expected criterion.
        evidence_root: Private directory for this attempt, after the room workers exit.

    Returns:
        Exact reward between zero and one, inclusive.

    Raises:
        ValueError: The result is incomplete, duplicated, or lacks supporting evidence.
    """
    root = evidence_root.resolve(strict=True)
    expected = {key for group in groups for key in group.checks}
    passed = set()
    seen = set()
    for row in observations:
        if row.check not in expected or row.check in seen or not row.reason.strip():
            raise ValueError(f"Invalid observation for {row.check!r}")
        if row.status not in {"passed", "failed", "skipped"}:
            raise ValueError(f"Unknown observation status {row.status!r}")
        if row.status == "passed":
            if not row.evidence:
                raise ValueError(f"Missing evidence for {row.check}")
            for handle in row.evidence:
                relative = Path(handle)
                evidence_file = root / relative
                if (
                    not handle.strip()
                    or relative.is_absolute()
                    or ".." in relative.parts
                    or not evidence_file.is_file()
                    or evidence_file.resolve() != evidence_file
                    or evidence_file.stat().st_size == 0
                ):
                    raise ValueError(f"Invalid evidence for {row.check}: {handle!r}")
            passed.add(row.check)
        seen.add(row.check)
    if seen != expected:
        raise ValueError(f"Runner did not resolve {sorted(expected - seen)}")
    return sum(
        (
            Fraction(
                group.weight * len(passed.intersection(group.checks)),
                100 * len(group.checks),
            )
            for group in groups
        ),
        start=Fraction(0),
    )


def unplayable(groups: tuple[Group, ...], reason: str) -> tuple[CheckResult, ...]:
    """Record why a confirmed empty or unbuildable submission could not be played.

    Args:
        groups: The fixed evaluation groups.
        reason: Concrete candidate failure observed after confirming artifact transfer.

    Returns:
        One explained zero-credit result per criterion, including the failed build gate.
    """
    return tuple(
        CheckResult(key, "failed" if key == "delivery.linux" else "skipped", reason)
        for group in groups
        for key in group.checks
    )
