"""Independent acceptance checks, with CLI accuracy first.

Each check prepares its own inputs and attempts the operations it needs. Interface
metadata and help-text compliance are not execution prerequisites for other checks.
"""

from verifier.checks.test_accuracy import test_holdout_accuracy
from verifier.contracts import RegisteredCheck
from verifier.functional_registry import FUNCTIONAL_CHECKS

CHECKS = (
    RegisteredCheck("holdout_accuracy", test_holdout_accuracy),
    *FUNCTIONAL_CHECKS,
)
