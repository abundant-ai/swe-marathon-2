"""Every check, its prerequisites, and whether it gates the reward."""

from __future__ import annotations

from verifier.checks.test_accuracy import test_accuracy, test_counterfactual, test_fidelity
from verifier.checks.test_consistency import test_consistency
from verifier.checks.test_contract import test_contract
from verifier.checks.test_control import test_control
from verifier.checks.test_judges import test_report, test_theory
from verifier.contracts import RegisteredCheck

CHECKS: tuple[RegisteredCheck, ...] = (
    RegisteredCheck("contract", test_contract, (), mandatory=True),
    RegisteredCheck("consistency", test_consistency, ("contract",)),
    RegisteredCheck("shapley", test_accuracy, ("contract",)),
    RegisteredCheck("counterfactual", test_counterfactual, ("shapley",)),
    RegisteredCheck("fidelity", test_fidelity, ("shapley",)),
    RegisteredCheck("control", test_control, ("contract",)),
    # The judges run last and read the measured results above.
    RegisteredCheck("theory", test_theory, ("contract",)),
    RegisteredCheck("report", test_report, ("contract",)),
)
JUDGES = ("theory", "report")
