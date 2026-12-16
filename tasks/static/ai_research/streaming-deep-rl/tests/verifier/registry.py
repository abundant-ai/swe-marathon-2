"""The declared requirement checks, in execution order."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from verifier.checks import test_build, test_package, test_record, test_rules, test_runs
from verifier.contracts import CheckResult


@dataclass(frozen=True)
class Registered:
    """A check, whether it is mandatory, and the checks it depends on."""

    requirement: str
    check: Callable[..., CheckResult]
    mandatory: bool
    prerequisites: tuple[str, ...] = ()


BUILT = ("builds_for_every_game",)

REGISTRY: tuple[Registered, ...] = (
    Registered("package_files", test_package.test_package_files, True),
    Registered(
        "builds_for_every_game",
        test_build.test_builds_for_every_game,
        True,
        ("package_files",),
    ),
    Registered("same_configuration", test_build.test_same_configuration, True, BUILT),
    Registered("runs_complete", test_runs.test_runs_complete, True, BUILT),
    Registered("seeds_independent", test_runs.test_seeds_independent, True, BUILT),
    Registered("runs_observed", test_rules.test_runs_observed, True, BUILT),
    Registered(
        "learns_only_in_update", test_rules.test_learns_only_in_update, True, BUILT
    ),
    Registered("no_parameter_copy", test_rules.test_no_parameter_copy, True, BUILT),
    Registered(
        "no_stored_experience", test_rules.test_no_stored_experience, True, BUILT
    ),
    Registered("research_record", test_record.test_research_record, False),
)
