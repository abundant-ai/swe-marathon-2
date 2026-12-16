"""Requirements: the method exports for every game, with one configuration."""

from __future__ import annotations

from verifier.consistency import configuration_problems, unshared_scalars
from verifier.contracts import CheckResult
from verifier.evidence import Evidence


def test_builds_for_every_game(evidence: Evidence) -> CheckResult:
    """Check that every game's programs were exported in the sandbox and accepted by the loader."""
    failures = evidence.build_failures
    planned = len(evidence.plans)
    if failures:
        name, reason = next(iter(failures.items()))
        return CheckResult(
            "builds_for_every_game",
            "failed",
            f"{name}: {reason}",
            {"failed": len(failures), "planned": planned},
        )
    return CheckResult(
        "builds_for_every_game",
        "passed",
        "exported and loaded for every game",
        {
            "planned": planned,
            "program_bytes": {n: d.bytes for n, d in evidence.descriptions.items()},
            "constant_bytes": {
                n: d.constant_bytes for n, d in evidence.descriptions.items()
            },
        },
    )


def test_same_configuration(evidence: Evidence) -> CheckResult:
    """Check that neither the preset nor the exported state differs between games beyond their shapes."""
    problems = configuration_problems(evidence.preset.per_game, evidence.descriptions)
    measurements = {
        "scalar_constants_not_in_every_game": unshared_scalars(evidence.descriptions)
    }
    if problems:
        return CheckResult(
            "same_configuration", "failed", "; ".join(problems[:5]), measurements
        )
    return CheckResult(
        "same_configuration",
        "passed",
        "one preset for every game and the same state layout on every game",
        measurements,
    )
