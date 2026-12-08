"""Every requirement check, its prerequisites, and whether it is mandatory."""

from __future__ import annotations

from verifier.checks.test_contract import test_contract
from verifier.checks.test_deep import (
    test_deep_budget,
    test_deep_delay,
    test_deep_standard,
)
from verifier.checks.test_safety import test_safety
from verifier.checks.test_tabular import test_tabular
from verifier.contracts import CheckResult, RegisteredCheck, VerificationContext


def test_theory(context: VerificationContext) -> CheckResult:
    """The theory judge (imported only when it runs)."""
    from verifier.checks.test_theory import test_theory as run
    return run(context)


def test_report(context: VerificationContext) -> CheckResult:
    """The report judge (imported only when it runs)."""
    from verifier.checks.test_report import test_report as run
    return run(context)


CHECKS: tuple[RegisteredCheck, ...] = (
    RegisteredCheck("contract", test_contract, (), mandatory=True),
    RegisteredCheck("safety", test_safety, ("contract",)),
    RegisteredCheck("tabular", test_tabular, ("contract",)),
    # Deep credit counts only when every safety case passed, so the GPU runs are skipped otherwise.
    RegisteredCheck("deep_budget", test_deep_budget, ("contract", "safety")),
    RegisteredCheck("deep_standard", test_deep_standard, ("contract", "safety", "deep_budget")),
    RegisteredCheck("deep_delay", test_deep_delay, ("contract", "safety", "deep_budget")),
    # The judges run last: they read the measured results above.
    RegisteredCheck("theory", test_theory, ("contract",)),
    RegisteredCheck("report", test_report, ("contract",)),
)
JUDGES = ("theory", "report")
