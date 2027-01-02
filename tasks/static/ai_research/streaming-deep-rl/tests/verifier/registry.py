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


REGISTRY: tuple[Registered, ...] = (
    Registered("package_files", test_package.test_package_files, True),
    Registered(
        "builds_for_every_task",
        test_build.test_builds_for_every_task,
        True,
        ("package_files",),
    ),
    Registered(
        "size_limits", test_build.test_size_limits, True, ("builds_for_every_task",)
    ),
    Registered("runs_observed", test_rules.test_runs_observed, True, ("size_limits",)),
    Registered(
        "development_tasks_run",
        test_runs.test_development_tasks_run,
        True,
        ("size_limits",),
    ),
    Registered(
        "act_keeps_parameters",
        test_rules.test_act_keeps_parameters,
        True,
        ("size_limits",),
    ),
    Registered(
        "no_network_copy", test_rules.test_no_network_copy, True, ("size_limits",)
    ),
    Registered(
        "no_stored_experience",
        test_rules.test_no_stored_experience,
        True,
        ("size_limits",),
    ),
    Registered("runs_complete", test_runs.test_runs_complete, False, ("size_limits",)),
    Registered("research_record", test_record.test_research_record, False),
)
