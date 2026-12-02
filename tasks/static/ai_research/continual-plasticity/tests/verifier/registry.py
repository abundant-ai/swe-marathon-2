"""Requirement checks in execution order.

``package_limits`` is the gate: when it fails the reward is zero and nothing
is run. ``learner_runs`` runs every evaluation seed and fails when any seed
did not complete; a failed seed costs only that seed, which counts as zero in
the late accuracy. ``late_accuracy`` supplies the reward, which is the late
accuracy over all seeds. ``passed`` needs all three. ``source_review`` is
report-only.

``package_limits`` and ``source_review`` do nothing but read what the
submission delivered, so an unexpected exception in one of them is the
delivery's doing and never an evaluation error. ``learner_runs`` classifies
the learner's failures itself and raises only for the trusted side.
"""

from verifier.checks import test_late_accuracy as accuracy
from verifier.checks import test_learner_runs as runs
from verifier.checks import test_package as package
from verifier.checks import test_source_review as review
from verifier.contracts import RegisteredCheck

CHECKS = (
    RegisteredCheck("package_limits", package.test_package_limits, on_error="failed"),
    RegisteredCheck("source_review", review.test_source_review, on_error="skipped"),
    RegisteredCheck("learner_runs", runs.test_learner_runs, ("package_limits",)),
    RegisteredCheck("late_accuracy", accuracy.test_late_accuracy, ("package_limits",)),
)

GATES = ("package_limits",)
MANDATORY = (*GATES, "learner_runs", "late_accuracy")
# The conditions of ``passed`` other than the accuracy, shown with their
# reasons in the report's ``gates`` section.
REPORTED_CONDITIONS = ("package_limits", "learner_runs")
REPORT_ONLY = ("source_review",)
