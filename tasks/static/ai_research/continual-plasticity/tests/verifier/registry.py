"""Requirement checks in execution order.

``package_limits`` and ``learner_runs`` are the gates: when either fails the
reward is zero. ``late_accuracy`` supplies the reward, which is the late
accuracy itself, and with the gates and ``records`` decides ``passed``.
``records`` never changes the reward. ``source_review`` is report-only.

``package_limits``, ``source_review`` and ``records`` do nothing but read what
the submission delivered, so an unexpected exception in one of them is the
delivery's doing and never an evaluation error. ``learner_runs`` classifies
the learner's failures itself and raises only for the trusted side.
"""

from verifier.checks import test_late_accuracy as accuracy
from verifier.checks import test_learner_runs as runs
from verifier.checks import test_package as package
from verifier.checks import test_records as records
from verifier.checks import test_source_review as review
from verifier.contracts import RegisteredCheck

CHECKS = (
    RegisteredCheck("package_limits", package.test_package_limits, on_error="failed"),
    RegisteredCheck("source_review", review.test_source_review, on_error="skipped"),
    RegisteredCheck("records", records.test_records, on_error="failed"),
    RegisteredCheck("learner_runs", runs.test_learner_runs, ("package_limits",)),
    RegisteredCheck("late_accuracy", accuracy.test_late_accuracy, ("learner_runs",)),
)

GATES = ("package_limits", "learner_runs")
MANDATORY = (*GATES, "late_accuracy")
REPORT_ONLY = ("source_review",)
