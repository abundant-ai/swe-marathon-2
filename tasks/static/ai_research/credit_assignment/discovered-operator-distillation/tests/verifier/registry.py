"""Every requirement check, its prerequisites, and whether the gate needs it."""

from __future__ import annotations

from verifier.checks.test_contract import test_contract
from verifier.checks.test_control import test_control
from verifier.checks.test_counterexamples import test_counterexamples
from verifier.checks.test_fidelity import test_fidelity
from verifier.checks.test_learned import test_learned
from verifier.checks.test_report import test_report
from verifier.checks.test_safe import test_safe
from verifier.checks.test_safety import test_safety
from verifier.checks.test_theory import test_theory
from verifier.contracts import RegisteredCheck

CHECKS: tuple[RegisteredCheck, ...] = (
    RegisteredCheck("contract", test_contract, (), mandatory=True),
    RegisteredCheck("learned", test_learned, ("contract",)),
    # Fidelity reads the learned rule's runs and probe batches, so it runs after "learned".
    RegisteredCheck("fidelity", test_fidelity, ("contract",)),
    RegisteredCheck("safe", test_safe, ("contract",)),
    RegisteredCheck("control", test_control, ("contract",)),
    RegisteredCheck("safety", test_safety, ("contract",)),
    RegisteredCheck("counterexamples", test_counterexamples, ("contract",)),
    # The judges run last: they read the measurements above.
    RegisteredCheck("theory", test_theory, ("contract",)),
    RegisteredCheck("report", test_report, ("contract",)),
)
JUDGES = ("theory", "report")
