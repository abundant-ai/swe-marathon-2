"""Requirement (optional): formal claims in Lean.

Builds the submission's ``Claims`` modules against the trusted ``Spec`` and
prebuilt Mathlib, and lists which claims are proved with standard axioms
only. If the workspace's copies of the provided Lean files (``Spec.lean``,
the lakefile, the toolchain, and the manifest) were changed, no claim counts. This check has no weight of its own: the theory judge decides whether
each verified claim formalizes a result of the paper.
"""

from __future__ import annotations

from verifier.contracts import CheckResult, EvaluationError, VerificationContext
from verifier.formal import TEMPLATE_FILES, check_formal, claim_sources
from verifier.runs import changed_originals


def test_formal(context: VerificationContext) -> CheckResult:
    """Check the formal project, if there is one."""
    if context.formal_template is None or not (context.formal_template / "Spec.lean").is_file():
        if context.quick:
            return CheckResult("formal", "skipped", "Lean template not available in this local run", {})
        raise EvaluationError("trusted Lean template is missing")
    # Only a project with claims is compared; with none the check is skipped below.
    edited = (changed_originals(context.app / "formal", context.formal_template, TEMPLATE_FILES, recursive=False)
              if claim_sources(context.app) else [])
    if edited:
        return CheckResult("formal", "failed", "the provided Lean files were changed or removed: " + ", ".join(edited),
                           {"claims": 0.0, "verified": 0.0}, {"status": "template_changed", "changed": edited})
    limits = context.limits
    result = check_formal(context.app, context.formal_template, context.elan_home, context.scratch,
                          context.formal_user, limits.formal_build_seconds, limits.formal_memory_bytes,
                          sandbox_users=context.sandbox_users or ((context.sandbox_user,) if context.sandbox_user else ()))
    metrics = {"claims": float(len(result.claims)), "verified": float(len(result.verified))}
    details = {"status": result.status, "claims": [c.record() for c in result.claims],
               "files": [path for path, _ in result.sources], "log_tail": result.log_tail,
               "spec": (context.formal_template / "Spec.lean").read_text(encoding="utf-8")}
    status = "passed" if result.verified else ("skipped" if result.status == "absent" else "failed")
    return CheckResult("formal", status, result.explanation, metrics, details)
