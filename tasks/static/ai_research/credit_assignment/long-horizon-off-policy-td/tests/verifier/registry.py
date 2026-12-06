"""Every requirement check, its prerequisites, and whether it is mandatory."""

from __future__ import annotations

from verifier.checks.test_accuracy import test_accuracy
from verifier.checks.test_contract import test_contract
from verifier.checks.test_control import test_control
from verifier.checks.test_formal import test_formal
from verifier.checks.test_report import test_report
from verifier.checks.test_stability import test_stability
from verifier.checks.test_tabular import test_tabular
from verifier.checks.test_theory import test_theory
from verifier.contracts import RegisteredCheck

CHECKS: tuple[RegisteredCheck, ...] = (
    RegisteredCheck("contract", test_contract, (), mandatory=True),
    RegisteredCheck("stability", test_stability, ("contract",)),
    # Tabular and accuracy speed credit count only if stability passed, so stability runs first.
    RegisteredCheck("tabular", test_tabular, ("contract",)),
    RegisteredCheck("accuracy", test_accuracy, ("contract",)),
    RegisteredCheck("control", test_control, ("contract",)),
    RegisteredCheck("formal", test_formal, ("contract",)),
    # The judges run last: they read the measured results and formal claims above.
    RegisteredCheck("theory", test_theory, ("contract",)),
    RegisteredCheck("report", test_report, ("contract",)),
)
JUDGES = ("theory", "report")
