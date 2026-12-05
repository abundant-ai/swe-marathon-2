"""Every requirement check, its prerequisites, and whether it is mandatory."""

from __future__ import annotations

from verifier.checks.test_accuracy import test_accuracy
from verifier.checks.test_contract import test_contract
from verifier.checks.test_control import test_control
from verifier.checks.test_stability import test_stability
from verifier.checks.test_tabular import test_tabular
from verifier.contracts import RegisteredCheck

CHECKS: tuple[RegisteredCheck, ...] = (
    RegisteredCheck("contract", test_contract, (), mandatory=True),
    RegisteredCheck("stability", test_stability, ("contract",)),
    RegisteredCheck("tabular", test_tabular, ("contract",)),
    RegisteredCheck("accuracy", test_accuracy, ("contract",)),
    RegisteredCheck("control", test_control, ("contract",)),
)
